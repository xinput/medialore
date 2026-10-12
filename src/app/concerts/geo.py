"""Home location of a user and the distance filter for concert search."""

import logging
import math

import requests
from django.core.cache import cache

logger = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "Medialore (self-hosted media tracker)"
TIMEOUT = 10
EARTH_RADIUS_KM = 6371.0
GEOCODE_CACHE_TIMEOUT = 60 * 60 * 24 * 30


def geocode(place):
    """Return (lat, lon, display name) of a place via OpenStreetMap, or None."""
    place = (place or "").strip()
    if not place:
        return None
    cache_key = f"geocode_{place.lower()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return tuple(cached) or None
    try:
        response = requests.get(
            NOMINATIM_URL,
            params={"q": place, "format": "json", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        hits = response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning("Geocoding %r failed: %s", place, error)
        return None  # not cached: try again next time
    result = ()
    if hits:
        hit = hits[0]
        result = (float(hit["lat"]), float(hit["lon"]), hit.get("display_name", ""))
    cache.set(cache_key, list(result), GEOCODE_CACHE_TIMEOUT)
    return result or None


def distance_km(lat1, lon1, lat2, lon2):
    """Return the great-circle distance between two points in km."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def user_area(user):
    """Return (lat, lon, radius_km) of the user's home area, or None if unset."""
    if user.concert_home_lat is None or user.concert_home_lon is None:
        return None
    return (user.concert_home_lat, user.concert_home_lon, user.concert_radius_km)


def is_near(area, lat, lon):
    """Return True when a point is inside the area.

    Results without coordinates are kept: there is nothing to judge them by.
    """
    if area is None or lat is None or lon is None:
        return True
    home_lat, home_lon, radius = area
    return distance_km(home_lat, home_lon, lat, lon) <= radius
