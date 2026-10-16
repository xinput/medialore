"""Download, store and remove concert posters.

Eventim drops a product (and maybe its image) after the event, so posters
are copied to disk when a concert is tracked. Only a few known image paths
are fetched (Eventim, Deezer artist pictures, the configured degoog image
proxy), which keeps this from becoming a way to make the server fetch
arbitrary URLs.
"""

import io
import logging
from pathlib import Path
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.urls import reverse
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

# (host, path prefix) pairs that may be fetched over https
ALLOWED_SOURCES = (
    ("www.eventim.de", "/obj/"),
    ("cdn-images.dzcdn.net", "/images/artist/"),
    ("e-cdns-images.dzcdn.net", "/images/artist/"),
)
DEGOOG_PROXY_PATH = "/api/proxy/image"
MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 10
UPLOAD_MAX_SIDE = 1200


def poster_dir():
    """Return the directory that holds the poster files."""
    return Path(settings.CONCERT_POSTER_DIR)


def poster_url(filename):
    """Return the URL that serves a stored poster.

    Posters are cached for a year under a fixed name, so the file's mtime
    is added to make browsers load a replaced poster.
    """
    url = reverse("concert_poster", args=[filename])
    try:
        version = int((poster_dir() / filename).stat().st_mtime)
    except OSError:
        return url
    return f"{url}?v={version}"


def _degoog_proxy(parts):
    degoog = urlsplit(settings.DEGOOG_URL or "")
    return bool(
        degoog.hostname
        and parts.scheme == degoog.scheme
        and parts.netloc == degoog.netloc
        and parts.path == DEGOOG_PROXY_PATH
    )


def allowed(url):
    """Return True for image URLs the server may download."""
    parts = urlsplit(url or "")
    if _degoog_proxy(parts):
        return True
    return parts.scheme == "https" and any(
        parts.hostname == host and parts.path.startswith(prefix)
        for host, prefix in ALLOWED_SOURCES
    )


def _read_limited(response):
    """Return the body, or None when it is larger than MAX_BYTES."""
    declared = response.headers.get("Content-Length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        return None
    body = bytearray()
    for chunk in response.iter_content(64 * 1024):
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            return None
    return bytes(body)


def _save_webp(image, item, max_side=None):
    """Save an opened image as the item's WebP poster; return the filename."""
    converted = image.convert("RGB")
    if max_side:
        converted.thumbnail((max_side, max_side))
    filename = f"{item.pk}.webp"
    poster_dir().mkdir(parents=True, exist_ok=True)
    converted.save(poster_dir() / filename, "WEBP", quality=85)
    return filename


def store_uploaded_poster(item, upload):
    """Store a poster the user uploaded; return its filename or "".

    Uploads can be photos of a printed poster, so they are scaled down.
    """
    if upload.size > MAX_BYTES:
        return ""
    try:
        with Image.open(upload) as image:
            return _save_webp(image, item, max_side=UPLOAD_MAX_SIDE)
    # DecompressionBombError (too many pixels) is not an OSError.
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        logger.warning("Uploaded concert poster for %s: %s", item, error)
        return ""


def download_poster(item, url, *, max_side=None, accept=None):
    """Store the poster of an item as WebP; return its filename or "".

    accept(image) can reject an image (wrong shape) before it is stored.
    Never raises for network or image problems: the concert is tracked
    either way and the poster can be retried later.
    """
    if not allowed(url):
        logger.warning("Concert poster %s: host or path not allowed", url)
        return ""
    try:
        response = requests.get(
            url, timeout=TIMEOUT, stream=True, allow_redirects=False
        )
        if response.status_code != requests.codes.ok:
            logger.warning("Concert poster %s: HTTP %s", url, response.status_code)
            return ""
        if not response.headers.get("Content-Type", "").startswith("image/"):
            logger.warning("Concert poster %s: not an image", url)
            return ""
        body = _read_limited(response)
        if body is None:
            logger.warning("Concert poster %s: larger than %s bytes", url, MAX_BYTES)
            return ""
        with Image.open(io.BytesIO(body)) as image:
            accepted = accept is None or accept(image)
            return _save_webp(image, item, max_side=max_side) if accepted else ""
    except (
        requests.RequestException,
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
    ) as error:
        logger.warning("Concert poster %s: %s", url, error)
        return ""


def delete_poster(filename):
    """Remove a stored poster file if it exists."""
    if filename:
        (poster_dir() / Path(filename).name).unlink(missing_ok=True)
