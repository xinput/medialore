"""setlist.fm provider for past concerts and their setlists.

API documentation: https://api.setlist.fm/docs/1.0/index.html
Free for non-commercial use only; every page that shows setlist data must
link back to setlist.fm. The API has no event entity: one setlist is one
act at one venue on one date, so a concert is grouped by venue and date.
"""

import datetime
import logging
import re
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers
from app.concerts import geo
from app.concerts.text import norm_name
from app.models import MediaTypes, Sources
from app.providers import services

logger = logging.getLogger(__name__)
base_url = "https://api.setlist.fm/rest/1.0"

RESULTS_PER_PAGE = 20  # fixed by setlist.fm
ARTIST_CACHE_TIMEOUT = 60 * 60 * 24 * 7
EVENT_CACHE_TIMEOUT = 60 * 60 * 6
# A festival day of a big festival rarely has more than 100 setlists.
MAX_DAY_PAGES = 5
# Setlists read for a search limited to the user's area (100 shows)
AREA_PAGES = 5
STAGE_RE = re.compile(r"\b(stage|bühne|buhne|tent|zelt)\b", re.IGNORECASE)


def enabled():
    """Return True when a setlist.fm API key is configured."""
    return bool(settings.SETLISTFM_API)


def handle_error(error):
    """Handle setlist.fm API errors."""
    raise services.ProviderAPIError(Sources.SETLISTFM.value, error)


def _get(path, params):
    """Call the API; raise ProviderAPIError without a key or on HTTP errors."""
    if not enabled():
        raise services.ProviderAPIError(
            Sources.SETLISTFM.value,
            None,
            "no SETLISTFM_API key configured",
        )
    try:
        return services.api_request(
            Sources.SETLISTFM.value,
            "GET",
            f"{base_url}{path}",
            params=params,
            headers={"x-api-key": settings.SETLISTFM_API, "Accept": "application/json"},
        )
    except requests.exceptions.HTTPError as error:
        # setlist.fm answers 404 for searches without results
        if getattr(error.response, "status_code", None) == requests.codes.not_found:
            return {}
        handle_error(error)


def to_iso(api_date):
    """Convert setlist.fm's dd-MM-yyyy to yyyy-mm-dd."""
    day, month, year = api_date.split("-")
    return datetime.date(int(year), int(month), int(day)).isoformat()


def to_api(iso_date):
    """Convert yyyy-mm-dd to setlist.fm's dd-MM-yyyy."""
    return datetime.date.fromisoformat(iso_date).strftime("%d-%m-%Y")


def resolve_artist(name):
    """Return {mbid, name} of the act, preferring an exact name match."""
    key = norm_name(name)
    cache_key = f"setlistfm_artist_{key}"
    artist = cache.get(cache_key)
    if artist is None:
        data = _get("/search/artists", {"artistName": name, "sort": "relevance"})
        candidates = data.get("artist") or []
        match = next(
            (a for a in candidates if norm_name(a.get("name")) == key),
            candidates[0] if candidates else None,
        )
        artist = {"mbid": match["mbid"], "name": match["name"]} if match else {}
        cache.set(cache_key, artist, ARTIST_CACHE_TIMEOUT)
    return artist or None


def parse_setlist(raw):
    """Return one entry of ConcertEvent.setlists for a setlist.fm setlist."""
    venue = raw.get("venue") or {}
    sets = []
    for raw_set in (raw.get("sets") or {}).get("set") or []:
        songs = [
            {
                "name": song.get("name") or "",
                "cover": (song.get("cover") or {}).get("name"),
                "with": (song.get("with") or {}).get("name"),
                "tape": bool(song.get("tape")),
                "info": song.get("info") or "",
            }
            for song in raw_set.get("song") or []
        ]
        sets.append(
            {
                "name": raw_set.get("name") or "",
                "encore": raw_set.get("encore") or 0,
                "songs": songs,
            }
        )
    return {
        "setlist_id": raw.get("id") or "",
        "url": raw.get("url") or "",
        "tour": (raw.get("tour") or {}).get("name") or "",
        "date": to_iso(raw["eventDate"]),
        "venue_id": venue.get("id") or "",
        "venue_name": venue.get("name") or "",
        "last_updated": raw.get("lastUpdated") or "",
        "sets": sets,
    }


def _song_count(raw):
    return sum(
        len(s.get("song") or []) for s in (raw.get("sets") or {}).get("set") or []
    )


def _media_id(raw):
    return f"{raw['venue']['id']}_{to_iso(raw['eventDate'])}"


def concert_title(artist, tour, venue):
    """Return "Band - Tour", or "Band @ Venue" when there is no tour."""
    return f"{artist} - {tour}" if tour else f"{artist} @ {venue}"


def headliner_rank(name, tour, songs):
    """Return a sort key; the highest key is the headliner.

    setlist.fm has no running order. Support acts rarely have a tour of their
    own on setlist.fm, while the headliner's tour is often named after it.
    The longest setlist only decides between acts that look alike, because
    support setlists are sometimes entered more completely than the
    headliner's. (Setlist info is no help: headliner notes list the support.)
    """
    named_in_tour = bool(tour) and f" {norm_name(name)} " in f" {norm_name(tour)} "
    return (named_in_tour, bool(tour), songs)


def _raw_rank(raw):
    return headliner_rank(
        raw["artist"]["name"],
        (raw.get("tour") or {}).get("name") or "",
        _song_count(raw),
    )


def metadata_from_setlists(raws):
    """Build concert metadata from the setlists of one venue and date."""
    # Ties keep the API order (sorted() is stable).
    ordered = sorted(raws, key=_raw_rank, reverse=True)
    headliner = ordered[0]
    venue = headliner["venue"]
    city = venue.get("city") or {}
    coords = city.get("coords") or {}
    title = concert_title(
        headliner["artist"]["name"],
        (headliner.get("tour") or {}).get("name") or "",
        venue["name"],
    )
    setlists = {}
    for raw in ordered:
        setlists.setdefault(raw["artist"]["name"], parse_setlist(raw))
    return {
        "media_id": _media_id(headliner),
        "source": Sources.SETLISTFM.value,
        "media_type": MediaTypes.CONCERT.value,
        "source_url": venue.get("url") or headliner.get("url") or "",
        "title": title,
        "image": settings.IMG_NONE,
        "max_progress": None,
        "synopsis": "",
        "genres": [],
        "score": None,
        "score_count": None,
        "details": {},
        "concert": {
            "date": to_iso(headliner["eventDate"]),
            "time": None,
            "end_date": None,
            "venue_name": venue.get("name") or "",
            "city": city.get("name") or "",
            "country": (city.get("country") or {}).get("code") or "",
            "lat": coords.get("lat"),
            "lon": coords.get("long"),
            "setlistfm_venue_id": venue.get("id") or "",
            "artists": [
                {
                    "name": raw["artist"]["name"],
                    "mbid": raw["artist"].get("mbid") or "",
                    "headliner": raw is headliner,
                }
                for raw in ordered
            ],
            "tour_name": (headliner.get("tour") or {}).get("name") or "",
            "ticket_url": "",
            "poster_source_url": "",
            "is_festival": False,
            "info": headliner.get("info") or "",
            "setlists": setlists,
        },
    }


def _setlist_page(artist, page, year, city):
    """Return (setlists, total) of one API page for an artist."""
    params = {"artistMbid": artist["mbid"], "p": page}
    if year:
        params["year"] = year
    if city:
        params["cityName"] = city
    response = _get("/search/setlists", params)
    return response.get("setlist") or [], response.get("total") or 0


def _search_result(raw_group):
    metadata = metadata_from_setlists(raw_group)
    concert = metadata["concert"]
    return {
        "media_id": metadata["media_id"],
        "source": metadata["source"],
        "media_type": metadata["media_type"],
        "title": metadata["title"],
        "image": metadata["image"],
        "date": concert["date"],
        "city": concert["city"],
        "lat": concert["lat"],
        "lon": concert["lon"],
    }


def _grouped_results(raws):
    groups = {}
    for raw in raws:
        groups.setdefault(_media_id(raw), []).append(raw)
    return [_search_result(group) for group in groups.values()]


def _search_near(artist, page, year, city, area):
    """Search the first API pages and keep the shows inside the area.

    setlist.fm cannot filter by distance, so up to AREA_PAGES pages are read
    and paginated here.
    """
    raws = []
    for api_page in range(1, AREA_PAGES + 1):
        page_raws, total = _setlist_page(artist, api_page, year, city)
        raws.extend(page_raws)
        if api_page * RESULTS_PER_PAGE >= total:
            break
    results = _grouped_results(raws)
    nearby = [r for r in results if geo.is_near(area, r["lat"], r["lon"])]
    start = (page - 1) * RESULTS_PER_PAGE
    data = helpers.format_search_response(
        page, RESULTS_PER_PAGE, len(nearby), nearby[start : start + RESULTS_PER_PAGE]
    )
    return {**data, "hidden": len(results) - len(nearby)}


def search(query, page, year=None, city=None, area=None):
    """Search past concerts of an act, one result per venue and date.

    area (lat, lon, radius_km) keeps only shows near the user's home.
    """
    cache_key = (
        f"search_{Sources.SETLISTFM.value}_{MediaTypes.CONCERT.value}"
        f"_{query}_{page}_{year}_{city}_{area}"
    )
    data = cache.get(cache_key)
    if data is not None:
        return data

    artist = resolve_artist(query)
    if not artist:
        data = {**helpers.format_search_response(page, RESULTS_PER_PAGE, 0, [])}
    elif area:
        data = _search_near(artist, page, year, city, area)
    else:
        raws, total = _setlist_page(artist, page, year, city)
        data = helpers.format_search_response(
            page, RESULTS_PER_PAGE, total, _grouped_results(raws)
        )
    data.setdefault("hidden", 0)
    cache.set(cache_key, data)
    return data


def event(media_id):
    """Return the metadata of every act at one venue on one date."""
    cache_key = f"{Sources.SETLISTFM.value}_{MediaTypes.CONCERT.value}_{media_id}"
    data = cache.get(cache_key)
    if data is not None:
        return data

    venue_id, _, iso_date = media_id.rpartition("_")
    try:
        api_date = to_api(iso_date)
    except ValueError:
        api_date = None
    raws = venue_day(venue_id, iso_date) if venue_id and api_date else []
    if not raws:
        services.raise_not_found_error(
            Sources.SETLISTFM.value, media_id, MediaTypes.CONCERT.value
        )

    data = metadata_from_setlists(raws)
    cache.set(cache_key, data, EVENT_CACHE_TIMEOUT)
    return data


def is_stage_name(name):
    """Return True for festival stage venues like "Utopia Stage"."""
    return bool(STAGE_RE.search(name or ""))


def _city_key(city):
    """Normalize a city for comparing: "Nürburg/Eifel" -> "nurburg"."""
    return norm_name((city or "").split("/")[0])


def find_event(artist_name, iso_date, city):
    """Return the act's setlists on that date in that city.

    Falls back to the only show of the act that day when the city does not
    match (Eventim and setlist.fm spell some towns differently).
    """
    artist = resolve_artist(artist_name)
    if not artist:
        return []
    response = _get(
        "/search/setlists",
        {"artistMbid": artist["mbid"], "date": to_api(iso_date)},
    )
    raws = response.get("setlist") or []
    wanted = _city_key(city)
    matches = [
        raw
        for raw in raws
        if _city_key(((raw.get("venue") or {}).get("city") or {}).get("name")) == wanted
    ]
    if matches:
        return matches
    return raws if len(raws) == 1 else []


def festival_day(city, iso_date):
    """Return every setlist in a city on a date (all stages of a festival)."""
    raws = []
    for page in range(1, MAX_DAY_PAGES + 1):
        response = _get(
            "/search/setlists",
            {"cityName": city, "date": to_api(iso_date), "p": page},
        )
        raws.extend(response.get("setlist") or [])
        per_page = response.get("itemsPerPage") or RESULTS_PER_PAGE
        if page * per_page >= (response.get("total") or 0):
            break
    return raws


def venue_day(venue_id, iso_date):
    """Return every setlist at one venue on one date (the whole bill)."""
    response = _get("/search/setlists", {"venueId": venue_id, "date": to_api(iso_date)})
    return response.get("setlist") or []


def parse_last_updated(value):
    """Parse setlist.fm's lastUpdated ("2024-08-01T10:00:00.000+0000")."""
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
    except (TypeError, ValueError):
        return None


def attended(username, page):
    """Return one page of the setlists a user marked as attended ({} if unknown)."""
    return _get(f"/user/{quote(username, safe='')}/attended", {"p": page})
