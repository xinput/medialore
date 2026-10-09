"""Find a poster for concerts that came without one (setlist.fm imports).

Posters are looked up by image search on the configured degoog instance.
Search hits are noisy (merch, fan photos, other years), so a hit is only
taken automatically when its title names the act, the year and the tour,
venue or city. Otherwise the act's Deezer artist picture is used. The
detail page offers every candidate to pick from by hand.
"""

import base64
import binascii
import logging
import re
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from django.conf import settings
from django.utils import timezone

from app.concerts import posters
from app.concerts.text import norm_name
from app.models import ConcertEvent

logger = logging.getLogger(__name__)

TIMEOUT = 15
DEEZER_SEARCH_URL = "https://api.deezer.com/search/artist"
MAX_CANDIDATES = 12
# Downloads tried before giving up on the auto pick
MAX_AUTO_TRIES = 3
# Concert posters are portrait or square; wider images are photos or banners.
MIN_POSTER_RATIO = 0.95
NOT_POSTER_RE = re.compile(
    r"\b(t[\s-]?shirt|tee|hoodie|longsleeve|vinyl|lp|cd|ticket|tickets|cap"
    r"|beanie|mug|tasse|sticker|signed)\b",
    re.IGNORECASE,
)
POSTER_RE = re.compile(r"\b(poster|plakat|admat|flyer|tour|tournee)\b", re.IGNORECASE)
SHOP_HOSTS = ("etsy", "redbubble", "ebay", "amazon", "teepublic", "society6")


def enabled():
    """Return True when a degoog instance is configured."""
    return bool(settings.DEGOOG_URL)


def headliner(event):
    """Return the name of the event's headliner (first act as fallback)."""
    artists = event.artists or []
    lead = next((a for a in artists if a.get("headliner")), None)
    lead = lead or (artists[0] if artists else None)
    return (lead or {}).get("name") or ""


def _words(text):
    return f" {re.sub(r'[^0-9a-z]+', ' ', norm_name(text))} "


def _has(haystack, needle):
    needle = _words(needle).strip()
    return bool(needle) and f" {needle} " in haystack


def queries(event):
    """Return the image search queries for an event, most specific first."""
    artist = headliner(event)
    if not artist:
        return []
    year = event.date.year
    result = []
    if event.tour_name:
        result.append(f'"{artist}" {event.tour_name} {year} poster')
    result.append(f'"{artist}" {event.city} {year} poster')
    return result


def score(event, title, page_url):
    """Score a search hit; None when it cannot be this event's poster."""
    words = _words(title)
    artist = headliner(event)
    if not _has(words, artist) or NOT_POSTER_RE.search(title):
        return None
    if any(shop in (page_url or "") for shop in SHOP_HOSTS):
        return None
    points = 0
    if _has(words, str(event.date.year)):
        points += 3
    if event.tour_name and _has(words, event.tour_name):
        points += 3
    if _has(words, event.venue_name):
        points += 2
    if _has(words, (event.city or "").split("/")[0]):
        points += 2
    if POSTER_RE.search(title):
        points += 1
    return points


def is_confident(event, candidate):
    """Return True when a hit names the year and the tour, venue or city."""
    words = _words(candidate["title"])
    place = (
        (event.tour_name and _has(words, event.tour_name))
        or _has(words, event.venue_name)
        or _has(words, (event.city or "").split("/")[0])
    )
    return _has(words, str(event.date.year)) and bool(place)


def _degoog_images(query):
    try:
        response = requests.get(
            f"{settings.DEGOOG_URL}/api/search",
            params={"q": query, "type": "images"},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json().get("results") or []
    except (requests.RequestException, ValueError) as error:
        logger.warning("Poster search %r failed: %s", query, error)
        return []


def _proxied_url(proxy_url):
    """Return the original URL behind a degoog /api/proxy/image URL."""
    return (parse_qs(urlsplit(proxy_url).query).get("url") or [""])[0]


def _brave_source(thumbnail_url):
    """Return the image URL a Brave thumbnail was made from, or "".

    The path is /<sig>/<option>:.../<option>:.../<base64url of the source,
    split by slashes>.
    """
    parts = urlsplit(thumbnail_url)
    if parts.hostname != "imgs.search.brave.com":
        return ""
    segments = parts.path.strip("/").split("/")
    options = [i for i, segment in enumerate(segments) if ":" in segment]
    if not options:
        return ""
    encoded = "".join(segments[options[-1] + 1 :])
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        return base64.urlsafe_b64decode(padded).decode()
    except (binascii.Error, UnicodeDecodeError):
        return ""


def _hit_images(base, hit):
    """Return (image_url, thumbnail_url) of a hit, both absolute.

    degoog sometimes pairs a hit's thumbnail with another hit's full image.
    The thumbnail is what the user sees, so when the full image is not the
    one the thumbnail was made from, the thumbnail is downloaded instead.
    """
    image = urljoin(base, hit.get("imageUrl") or "") if hit.get("imageUrl") else ""
    thumb = urljoin(base, hit.get("thumbnail") or "") if hit.get("thumbnail") else ""
    if not thumb:
        return image, image
    source = _brave_source(_proxied_url(thumb))
    if not image or (source and source != _proxied_url(image)):
        return thumb, thumb
    return image, thumb


def search_candidates(event):
    """Return poster candidates from the web, best first."""
    if not enabled():
        return []
    base = f"{settings.DEGOOG_URL}/"
    found = {}
    for query in queries(event):
        for hit in _degoog_images(query):
            image_url, thumbnail = _hit_images(base, hit)
            if image_url in found or not posters.allowed(image_url):
                continue
            title = hit.get("title") or ""
            points = score(event, title, hit.get("url"))
            if points is None:
                continue
            found[image_url] = {
                "image_url": image_url,
                "thumbnail": thumbnail,
                "title": title,
                "page_url": hit.get("url") or "",
                "score": points,
            }
    ranked = sorted(found.values(), key=lambda c: c["score"], reverse=True)
    return ranked[:MAX_CANDIDATES]


def artist_picture(name):
    """Return the Deezer picture URL of an act, or ""."""
    if not name:
        return ""
    try:
        response = requests.get(
            DEEZER_SEARCH_URL, params={"q": name, "limit": 10}, timeout=TIMEOUT
        )
        response.raise_for_status()
        artists = response.json().get("data") or []
    except (requests.RequestException, ValueError) as error:
        logger.warning("Deezer artist search %r failed: %s", name, error)
        return ""
    key = norm_name(name)
    matches = [a for a in artists if norm_name(a.get("name")) == key]
    if not matches:
        return ""
    best = max(matches, key=lambda a: a.get("nb_fan") or 0)
    url = best.get("picture_xl") or ""
    # Deezer's placeholder for acts without a picture has an empty hash
    return "" if "/artist//" in url else url


def _poster_shaped(image):
    width, height = image.size
    return height >= width * MIN_POSTER_RATIO


def set_poster(event, filename):
    """Store a new poster filename on the event and its item."""
    event.poster = filename
    event.save(update_fields=["poster"])
    event.item.image = posters.poster_url(filename)
    event.item.save(update_fields=["image"])


def store_choice(event, url):
    """Download a picked candidate as the event's poster; return True on success."""
    filename = posters.download_poster(
        event.item, url, max_side=posters.UPLOAD_MAX_SIDE
    )
    if filename:
        set_poster(event, filename)
    return bool(filename)


def find_poster(event):
    """Find and store a poster for an event without one; return True if stored."""
    event.poster_searched_at = timezone.now()
    event.save(update_fields=["poster_searched_at"])
    confident = [c for c in search_candidates(event) if is_confident(event, c)]
    for candidate in confident[:MAX_AUTO_TRIES]:
        filename = posters.download_poster(
            event.item,
            candidate["image_url"],
            max_side=posters.UPLOAD_MAX_SIDE,
            accept=_poster_shaped,
        )
        if filename:
            set_poster(event, filename)
            return True
    picture = artist_picture(headliner(event))
    return bool(picture) and store_choice(event, picture)


def repair_missing_files():
    """Fix events whose poster file is gone; return how many were touched.

    Posters live on disk next to the database. A container without a volume
    for that directory loses them on every update while the database still
    points at them. Eventim posters are downloaded again; the others go back
    to the poster search.
    """
    repaired = 0
    for event in ConcertEvent.objects.select_related("item").exclude(poster=""):
        if (posters.poster_dir() / event.poster).is_file():
            continue
        repaired += 1
        source = event.poster_source_url
        filename = posters.download_poster(event.item, source) if source else ""
        if filename:
            set_poster(event, filename)
            continue
        event.poster = ""
        event.poster_searched_at = None
        event.save(update_fields=["poster", "poster_searched_at"])
        event.item.image = settings.IMG_NONE
        event.item.save(update_fields=["image"])
    return repaired


def events_without_poster(limit):
    """Return events with no provider poster that were never searched.

    Eventim events keep their poster_source_url; the weekly refresh retries
    those downloads.
    """
    return list(
        ConcertEvent.objects.select_related("item")
        .filter(poster="", poster_source_url="", poster_searched_at__isnull=True)
        .order_by("item_id")[:limit]
    )
