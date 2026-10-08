"""Keep concert metadata in a ConcertEvent so pages outlive the provider.

Both providers return one metadata shape whose "concert" dict uses the
ConcertEvent field names. Tracking writes that dict once; afterwards the
snapshot is the source for every page.
"""

from django.conf import settings
from django.utils import timezone

from app.concerts import sync
from app.concerts.posters import download_poster, poster_url
from app.models import ConcertEvent, MediaTypes, Sources, Status
from app.providers import eventim, setlistfm

SNAPSHOT_FIELDS = (
    "date",
    "time",
    "end_date",
    "venue_name",
    "city",
    "country",
    "lat",
    "lon",
    "setlistfm_venue_id",
    "artists",
    "tour_name",
    "ticket_url",
    "poster_source_url",
    "is_festival",
    "info",
    "setlists",
)


def _image(event):
    return poster_url(event.poster) if event.poster else settings.IMG_NONE


def metadata_from_event(event):
    """Return provider-shaped metadata for a stored concert event."""
    item = event.item
    concert = {field: getattr(event, field) for field in SNAPSHOT_FIELDS}
    concert["date"] = event.date.isoformat()
    concert["time"] = event.time.strftime("%H:%M") if event.time else None
    concert["end_date"] = event.end_date.isoformat() if event.end_date else None
    concert.update(
        poster=event.poster,
        hidden_venues=event.hidden_venues,
        eventim_listed=event.eventim_listed,
    )
    return {
        "media_id": item.media_id,
        "source": item.source,
        "media_type": MediaTypes.CONCERT.value,
        "source_url": event.ticket_url or _setlistfm_url(event),
        "title": item.title,
        "image": _image(event),
        "max_progress": None,
        "synopsis": "",
        "genres": [],
        "score": None,
        "score_count": None,
        "details": {},
        "concert": concert,
    }


def _setlistfm_url(event):
    first = next(iter(event.setlists.values()), {})
    return first.get("url", "")


def concert_metadata(media_id, source):
    """Return concert metadata: the snapshot if tracked, else the provider."""
    event = (
        ConcertEvent.objects.select_related("item")
        .filter(
            item__media_id=media_id,
            item__source=source,
            item__media_type=MediaTypes.CONCERT.value,
        )
        .first()
    )
    if event is not None:
        return metadata_from_event(event)
    if source == Sources.SETLISTFM.value:
        return setlistfm.event(media_id)
    return eventim.product(media_id)


def save_snapshot(item, metadata, *, sync_festival=True):
    """Store the event data of a newly tracked concert and fetch its poster.

    An existing snapshot (another user tracked it first) is kept as is.
    """
    defaults = {field: metadata["concert"].get(field) for field in SNAPSHOT_FIELDS}
    defaults = {key: value for key, value in defaults.items() if value is not None}
    event, created = ConcertEvent.objects.get_or_create(item=item, defaults=defaults)
    if created:
        event.refresh_from_db()  # turn ISO strings into date/time objects
        if event.poster_source_url:
            event.poster = download_poster(item, event.poster_source_url)
            event.save(update_fields=["poster"])
        # A festival stage tracked from Past search: pull in the other stages
        if (
            sync_festival
            and item.source == Sources.SETLISTFM.value
            and setlistfm.is_stage_name(event.venue_name)
        ):
            event.is_festival = True
            event.save(update_fields=["is_festival"])
            sync.sync_event(event)
    image = _image(event)
    if item.image != image:
        item.image = image
        item.save(update_fields=["image"])
    return event


def default_status(metadata):
    """Planning for upcoming concerts, Completed for past ones."""
    concert = metadata["concert"]
    last_day = concert.get("end_date") or concert["date"]
    if last_day >= timezone.localdate().isoformat():
        return Status.PLANNING.value
    return Status.COMPLETED.value
