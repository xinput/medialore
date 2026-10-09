"""Keep upcoming Eventim concerts current.

Eventim moves, sells out or drops shows. Once a week every upcoming tracked
show is looked up again; changes update the snapshot and the calendar, and
users planning to go get a message.
"""

import logging

from django.db.models import Exists, OuterRef

from app.concerts.display import format_date_line
from app.concerts.posters import download_poster, poster_url
from app.models import Concert, ConcertEvent, Sources, Status, UserMessage
from app.providers import eventim, services

logger = logging.getLogger(__name__)

REFRESHED_FIELDS = (
    "date",
    "time",
    "end_date",
    "venue_name",
    "city",
    "lat",
    "lon",
    "ticket_url",
    "is_festival",
)
# Changes worth telling the user about.
NOTIFY_FIELDS = {"date", "time", "venue_name", "city"}


def events_to_refresh(today):
    """Return upcoming Eventim events someone plans to attend."""
    planning = Concert.objects.filter(
        item=OuterRef("item"), status=Status.PLANNING.value
    )
    return (
        ConcertEvent.objects.filter(
            item__source=Sources.EVENTIM.value,
            date__gte=today,
        )
        .filter(Exists(planning))
        .select_related("item")
        .order_by("date")
    )


def _apply(event, concert):
    """Copy refreshed fields onto the event; return the changed field names."""
    before = {field: getattr(event, field) for field in REFRESHED_FIELDS}
    for field in REFRESHED_FIELDS:
        setattr(event, field, concert.get(field))
    event.save()
    event.refresh_from_db()  # ISO strings back to date/time objects
    return [f for f in REFRESHED_FIELDS if getattr(event, f) != before[f]]


def _notify(event, changed):
    if not NOTIFY_FIELDS & set(changed):
        return
    time = event.time.strftime("%H:%M") if event.time else None
    concerts = Concert.objects.filter(
        item=event.item, status=Status.PLANNING.value
    ).select_related("user")
    messages = []
    for concert in concerts:
        when = format_date_line(
            event.date, event.end_date, time, concert.user.date_format
        )
        text = f"{event.item.title}: now {when} at {event.venue_name}, {event.city}"
        messages.append(UserMessage(user=concert.user, message=text))
    UserMessage.objects.bulk_create(messages)


def _retry_poster(event):
    if event.poster or not event.poster_source_url:
        return
    filename = download_poster(event.item, event.poster_source_url)
    if filename:
        event.poster = filename
        event.save(update_fields=["poster"])
        event.item.image = poster_url(filename)
        event.item.save(update_fields=["image"])


def refresh_event(event):
    """Look the show up on Eventim again; return the changed field names."""
    try:
        metadata = eventim.find_product(event.item.media_id, event.item.title)
    except services.ProviderAPIError:
        # An outage is not a delisting: leave the event as it is.
        logger.warning("Eventim refresh failed for %s", event, exc_info=True)
        return []

    changed = []
    if metadata is None:
        if event.eventim_listed:
            event.eventim_listed = False
            event.save(update_fields=["eventim_listed"])
    else:
        if not event.eventim_listed:
            event.eventim_listed = True
            event.save(update_fields=["eventim_listed"])
        changed = _apply(event, metadata["concert"])
        _notify(event, changed)
        if {"date", "time"} & set(changed):
            event.item.fetch_releases(delay=False)
    _retry_poster(event)
    return changed
