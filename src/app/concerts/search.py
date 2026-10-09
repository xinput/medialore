"""Search upcoming (Eventim) and past (setlist.fm) concerts together."""

import datetime
import logging
from concurrent.futures import ThreadPoolExecutor

from app.concerts.text import norm_name
from app.models import Concert, Sources
from app.providers import eventim, services, setlistfm

logger = logging.getLogger(__name__)


def _subtitle(result):
    """Return "Sat 14 Nov 2026 · Berlin" for a result."""
    try:
        day = datetime.date.fromisoformat(result.get("date") or "")
    except ValueError:
        return result.get("city") or ""
    parts = [day.strftime("%a %-d %b %Y"), result.get("city") or ""]
    return " · ".join(part for part in parts if part)


def _section(run, source):
    """Run one provider search; turn provider errors into a notice."""
    try:
        data = run()
    except services.ProviderAPIError:
        logger.warning("Concert search: %s failed", source, exc_info=True)
        return {
            "page": 1,
            "total_pages": 0,
            "total_results": 0,
            "results": [],
            "hidden": 0,
            "error": f"{Sources(source).label} is unavailable right now.",
        }
    for result in data["results"]:
        result["subtitle"] = _subtitle(result)
    return {**data, "error": None}


def concert_search(
    query, page_upcoming, page_past, year=None, city=None, area=None
):
    """Return {"upcoming": section, "past": section} for the query.

    area (lat, lon, radius_km) limits both sections to the user's home area;
    a city typed for past shows replaces it there.
    """
    past_area = None if city else area
    with ThreadPoolExecutor(max_workers=2) as pool:
        upcoming = pool.submit(
            _section,
            lambda: eventim.search(query, page_upcoming, area=area),
            Sources.EVENTIM.value,
        )
        past = pool.submit(
            _section,
            lambda: setlistfm.search(
                query, page_past, year=year, city=city, area=past_area
            ),
            Sources.SETLISTFM.value,
        )
        return {"upcoming": upcoming.result(), "past": past.result()}


def mark_tracked_across_sources(user, enriched):
    """Attach the user's concert to results tracked through the other source.

    A show tracked from Eventim shows up again in setlist.fm results (and
    the other way round) under another id; date plus city identifies it.
    """
    missing = [entry for entry in enriched if entry["media"] is None]
    if not missing:
        return enriched
    tracked = {}
    concerts = Concert.objects.filter(user=user, item__concert_event__isnull=False)
    for concert in concerts.select_related("item__concert_event"):
        event = concert.item.concert_event
        tracked[(event.date.isoformat(), norm_name(event.city))] = concert
    for entry in missing:
        item = entry["item"]
        entry["media"] = tracked.get((item.get("date"), norm_name(item.get("city"))))
    return enriched
