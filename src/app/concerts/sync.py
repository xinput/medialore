"""Attach setlist.fm setlists to concerts after the show.

Runs nightly for due events and on demand from the detail page. Normal
shows are matched by the act's mbid, date and city; only festivals are
collected by city and date, because in a big city that also returns
unrelated concerts (the user can hide those stages).
"""

import datetime
import logging

from django.db.models import Q
from django.utils import timezone

from app.models import ConcertEvent, Status
from app.providers import services, setlistfm

logger = logging.getLogger(__name__)

# Days after the event's last day on which setlist.fm is checked again;
# setlists are often added or corrected in the days after a show.
CHECK_OFFSETS = (1, 3, 7, 14, 30)


def last_day(event):
    """Return the last day of the event."""
    return event.end_date or event.date


def is_due(event, today):
    """Return True when a check is due that has not run yet."""
    passed = [
        last_day(event) + datetime.timedelta(days=offset)
        for offset in CHECK_OFFSETS
        if last_day(event) + datetime.timedelta(days=offset) <= today
    ]
    if not passed:
        return False
    if event.setlists_checked_at is None:
        return True
    return timezone.localdate(event.setlists_checked_at) < passed[-1]


def due_events(today):
    """Return the events whose setlists should be checked today."""
    candidates = (
        ConcertEvent.objects.filter(
            Q(end_date__lte=today) | Q(end_date__isnull=True, date__lte=today),
            item__concert__status__in=[Status.PLANNING.value, Status.COMPLETED.value],
        )
        .select_related("item")
        .distinct()
    )
    return [event for event in candidates if is_due(event, today)]


def _match(event):
    """Find the event on setlist.fm through its acts; return a raw setlist."""
    for artist in event.artists:
        found = setlistfm.find_event(artist["name"], event.date.isoformat(), event.city)
        if found:
            return found[0]
    return None


def _apply_venue(event, raw):
    venue = raw.get("venue") or {}
    city = venue.get("city") or {}
    coords = city.get("coords") or {}
    event.setlistfm_venue_id = venue.get("id") or ""
    if not event.country:
        event.country = (city.get("country") or {}).get("code") or ""
    if event.lat is None and coords.get("lat") is not None:
        event.lat, event.lon = coords.get("lat"), coords.get("long")
    if setlistfm.is_stage_name(venue.get("name")):
        event.is_festival = True
    return city.get("name") or event.city


def _days(event):
    day = event.date
    while day <= last_day(event):
        yield day.isoformat()
        day += datetime.timedelta(days=1)


def _collect(event, city):
    if event.is_festival:
        raws = []
        for day in _days(event):
            raws.extend(setlistfm.festival_day(city, day))
        return raws
    if event.setlistfm_venue_id:
        return setlistfm.venue_day(event.setlistfm_venue_id, event.date.isoformat())
    return []


def _keyed(raws):
    """Return (key, parsed) pairs; an act on a second day gets a dated key."""
    seen = {}
    pairs = []
    for raw in sorted(raws, key=lambda r: setlistfm.to_iso(r["eventDate"])):
        parsed = setlistfm.parse_setlist(raw)
        name = raw["artist"]["name"]
        first_date = seen.setdefault(name, parsed["date"])
        key = name if first_date == parsed["date"] else f"{name} · {parsed['date']}"
        pairs.append((key, raw, parsed))
    return pairs


def _merge(event, raws):
    """Merge new setlists; return True when anything changed."""
    changed = False
    names = {artist["name"] for artist in event.artists}
    for key, raw, parsed in _keyed(raws):
        if parsed["venue_id"] in event.hidden_venues:
            continue
        stored = event.setlists.get(key)
        if stored is None or parsed["last_updated"] > stored.get("last_updated", ""):
            event.setlists[key] = parsed
            changed = True
        name = raw["artist"]["name"]
        if name not in names:
            names.add(name)
            event.artists.append(
                {
                    "name": name,
                    "mbid": raw["artist"].get("mbid") or "",
                    "headliner": False,
                }
            )
        newest = setlistfm.parse_last_updated(parsed["last_updated"])
        if newest and (
            event.setlists_last_updated is None or newest > event.setlists_last_updated
        ):
            event.setlists_last_updated = newest
    return changed


def sync_event(event):
    """Fetch setlists for one event; return True when they changed."""
    changed = False
    try:
        city = event.city.split("/")[0]
        if not event.setlistfm_venue_id:
            match = _match(event)
            if match is not None:
                city = _apply_venue(event, match)
        changed = _merge(event, _collect(event, city))
    except services.ProviderAPIError:
        logger.warning("Setlist sync failed for %s", event, exc_info=True)
    event.setlists_checked_at = timezone.now()
    event.save()
    return changed
