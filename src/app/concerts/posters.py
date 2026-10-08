"""Download, store and remove concert posters.

Eventim drops a product (and maybe its image) after the event, so posters
are copied to disk when a concert is tracked. Only Eventim's own image paths
are fetched, which keeps this from becoming a way to make the server fetch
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

ALLOWED_HOST = "www.eventim.de"
ALLOWED_PATH_PREFIX = "/obj/"
MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 10
UPLOAD_MAX_SIDE = 1200


def poster_dir():
    """Return the directory that holds the poster files."""
    return Path(settings.CONCERT_POSTER_DIR)


def poster_url(filename):
    """Return the URL that serves a stored poster."""
    return reverse("concert_poster", args=[filename])


def _allowed(url):
    parts = urlsplit(url or "")
    return (
        parts.scheme == "https"
        and parts.hostname == ALLOWED_HOST
        and parts.path.startswith(ALLOWED_PATH_PREFIX)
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
    except (UnidentifiedImageError, OSError) as error:
        logger.warning("Uploaded concert poster for %s: %s", item, error)
        return ""


def download_poster(item, url):
    """Store the poster of an item as WebP; return its filename or "".

    Never raises for network or image problems: the concert is tracked
    either way and the poster can be retried later.
    """
    if not _allowed(url):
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
            return _save_webp(image, item)
    except (requests.RequestException, UnidentifiedImageError, OSError) as error:
        logger.warning("Concert poster %s: %s", url, error)
        return ""


def delete_poster(filename):
    """Remove a stored poster file if it exists."""
    if filename:
        (poster_dir() / Path(filename).name).unlink(missing_ok=True)
