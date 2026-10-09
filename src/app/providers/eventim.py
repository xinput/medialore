"""Eventim provider for upcoming concerts.

Uses the public search API that eventim.de itself calls; no key needed.
Products disappear after the event, so tracked concerts are kept in a
ConcertEvent snapshot (see app.concerts.snapshot). The matching rules are
ported from Tunelore (apps/server/src/tunelore/events/eventim.ts).
"""

import logging
import re

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers
from app.concerts import geo
from app.concerts.text import (
    is_addon_product,
    is_seating_product,
    is_tribute,
    norm_name,
)
from app.models import MediaTypes, Sources
from app.providers import services

logger = logging.getLogger(__name__)
base_url = "https://public-api.eventim.com/websearch/search/api/exploration/v1/products"

RESULTS_PER_PAGE = 20
# Eventim pages hold 50 products; the search is fuzzy and relevance-sorted,
# so the query's own shows are on the first pages.
MAX_API_PAGES = 2
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
# Products stay openable and trackable for a month after a search.
PRODUCT_CACHE_TIMEOUT = 60 * 60 * 24 * 30


def handle_error(error):
    """Handle Eventim API errors."""
    raise services.ProviderAPIError(Sources.EVENTIM.value, error)


def _product_cache_key(media_id):
    return f"eventim_product_{media_id}"


def _fetch_products(query):
    """Return the raw products of the first API pages for the query."""
    products = []
    for page in range(1, MAX_API_PAGES + 1):
        try:
            data = services.api_request(
                Sources.EVENTIM.value,
                "GET",
                base_url,
                params={
                    "webId": settings.EVENTIM_WEB_ID,
                    "language": "de",
                    "search_term": query,
                    "categories": "Konzerte",
                    "top": 50,
                    "page": page,
                    "retail_partner": "EVE",
                },
            )
        except requests.exceptions.HTTPError as error:
            handle_error(error)
        products.extend(data.get("products") or [])
        if page >= (data.get("totalPages") or 1):
            break
    return products


def _matches(product, query_norm):
    """Return True when the product is a show of the searched act or event."""
    name = norm_name(product.get("name"))
    performers = [norm_name(a.get("name")) for a in product.get("attractions") or []]
    performers = [p for p in performers if p]
    escaped = re.escape(query_norm)

    exact = query_norm in performers
    # "Beartooth - Live 2026": the product is named after the act
    lead = re.search(
        rf"^{escaped}(?:\s*[-\u2013\u2014:|,(]|\s+(live|tour|tournee)\b|$)", name
    )
    # Inside the title only counts when Eventim lists no performers, otherwise
    # "Mr. President" in a Haddaway lineup would count as "President".
    word = not performers and re.search(rf"(?:^|[\s,/(]){escaped}(?:[\s,/)]|$)", name)
    if not (exact or lead or word):
        return False

    if is_tribute(" ".join([name, *performers])):
        return False
    # "Linkin Park by Living Theory" and "VOILÀ presents MOONBLOOM"
    if re.search(rf"^{escaped}(?:\s+\([^)]*\))?\s+by\s+", name):
        return False
    if re.search(rf"^{escaped}\s*[-\u2013\u2014:]?\s*(presents|prasentiert)\b", name):
        return False
    names = [a.get("name") or "" for a in product.get("attractions") or []]
    return not is_addon_product(product.get("name"), [query_norm, *names])


def _rank(metadata, query_norm):
    """Rank duplicate products of one show; the plain show product wins."""
    title = metadata["title"]
    names = [query_norm, *(a["name"] for a in metadata["concert"]["artists"])]
    if norm_name(title) == query_norm:
        return 3
    if is_addon_product(title, names):
        return 0
    if is_seating_product(title, names):
        return 1
    return 2


def _parse_coord(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize(product):
    """Return concert metadata for an Eventim product, or None without a date."""
    live = (product.get("typeAttributes") or {}).get("liveEntertainment") or {}
    start = live.get("startDate") or ""
    if not DATE_RE.match(start):
        return None

    location = live.get("location") or {}
    geo = location.get("geoLocation") or {}
    link = product.get("link") or ""
    if link and not link.startswith("http"):
        link = f"https://www.eventim.de{link}"

    date = start[:10]
    end = live.get("endDate") or ""
    end_date = end[:10] if DATE_RE.match(end) and end[:10] > date else None
    time = start[11:16] if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", start) else None

    names = [a.get("name") for a in product.get("attractions") or []]
    names = [n for n in names if n] or [product.get("name") or ""]
    title = product.get("name") or names[0]
    festival = end_date is not None
    # Festival products list the festival itself first ("Rock am Ring"), then
    # acts. A multi-day run named after the act ("koRn - EURO TOUR") keeps it.
    if (
        festival
        and len(names) > 1
        and not norm_name(title).startswith(norm_name(names[0]))
    ):
        names = names[1:]
    image = product.get("imageUrl") or ""

    return {
        "media_id": str(product["productId"]),
        "source": Sources.EVENTIM.value,
        "media_type": MediaTypes.CONCERT.value,
        "source_url": link,
        "title": title,
        "image": image or settings.IMG_NONE,
        "max_progress": None,
        "synopsis": "",
        "genres": [],
        "score": None,
        "score_count": None,
        "details": {},
        "concert": {
            "date": date,
            "time": time,
            "end_date": end_date,
            "venue_name": location.get("name") or "",
            "city": location.get("city") or "",
            "country": "",
            "lat": _parse_coord(geo.get("latitude", geo.get("lat"))),
            "lon": _parse_coord(geo.get("longitude", geo.get("lon", geo.get("lng")))),
            "setlistfm_venue_id": "",
            "artists": [
                {"name": name, "mbid": "", "headliner": index == 0 and not festival}
                for index, name in enumerate(names)
            ],
            "tour_name": "",
            "ticket_url": link,
            "poster_source_url": image,
            "is_festival": festival,
            "info": "",
            "setlists": {},
        },
    }


def _search_all(query):
    """Return all matching shows for the query, one per date and city."""
    query_norm = norm_name(query)
    best = {}
    for raw in _fetch_products(query):
        if not _matches(raw, query_norm):
            continue
        metadata = normalize(raw)
        if metadata is None:
            continue
        concert = metadata["concert"]
        key = (concert["date"], norm_name(concert["city"]))
        current = best.get(key)
        if current is None or _rank(metadata, query_norm) > _rank(current, query_norm):
            best[key] = metadata
    shows = sorted(best.values(), key=lambda m: m["concert"]["date"])
    for metadata in shows:
        cache.set(
            _product_cache_key(metadata["media_id"]),
            metadata,
            timeout=PRODUCT_CACHE_TIMEOUT,
        )
    return shows


def search(query, page, area=None):
    """Search Eventim for upcoming shows of an act or festival.

    area (lat, lon, radius_km) keeps only shows near the user's home.
    """
    cache_key = f"search_{Sources.EVENTIM.value}_{MediaTypes.CONCERT.value}_{query}"
    shows = cache.get(cache_key)
    if shows is None:
        shows = _search_all(query)
        cache.set(cache_key, shows)
    else:
        # Keep the per-product entries alive for the detail page
        for metadata in shows:
            cache.set(
                _product_cache_key(metadata["media_id"]),
                metadata,
                timeout=PRODUCT_CACHE_TIMEOUT,
            )

    nearby = [
        m
        for m in shows
        if geo.is_near(area, m["concert"].get("lat"), m["concert"].get("lon"))
    ]
    hidden = len(shows) - len(nearby)
    shows = nearby

    start = (page - 1) * RESULTS_PER_PAGE
    results = [
        {
            "media_id": m["media_id"],
            "source": m["source"],
            "media_type": m["media_type"],
            "title": m["title"],
            "image": m["image"],
            "date": m["concert"]["date"],
            "city": m["concert"]["city"],
        }
        for m in shows[start : start + RESULTS_PER_PAGE]
    ]
    data = helpers.format_search_response(page, RESULTS_PER_PAGE, len(shows), results)
    return {**data, "hidden": hidden}


def product(media_id):
    """Return the metadata of a product seen in a recent search.

    Eventim has no lookup by id, so only products from cached searches can be
    opened before they are tracked.
    """
    metadata = cache.get(_product_cache_key(media_id))
    if metadata is None:
        services.raise_not_found_error(
            Sources.EVENTIM.value, media_id, MediaTypes.CONCERT.value
        )
    return metadata


def find_product(media_id, title):
    """Find a tracked product again by searching its title.

    Only the same productId counts; another show with the same title (other
    city or date) is a different product. Returns None when it is gone.
    """
    for raw in _fetch_products(title):
        if str(raw.get("productId")) == str(media_id):
            return normalize(raw)
    return None


def ensure_product(media_id, title):
    """Cache a product again from its title when the search cache expired."""
    if cache.get(_product_cache_key(media_id)) is not None:
        return
    metadata = find_product(media_id, title)
    if metadata is not None:
        cache.set(_product_cache_key(media_id), metadata, timeout=PRODUCT_CACHE_TIMEOUT)
