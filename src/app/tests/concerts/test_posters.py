"""Tests for concert poster storage and serving."""

import io
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from app.concerts import posters
from app.models import Item, MediaTypes, Sources
from app.tests.concerts.test_models import make_event

POSTER_URL = "https://www.eventim.de/obj/mam/germany/ef/30/x_222x222.jpg"


def jpeg_bytes(size=(222, 222)):
    """Return a small JPEG."""
    buffer = io.BytesIO()
    Image.new("RGB", size, "red").save(buffer, "JPEG")
    return buffer.getvalue()


def response(body=b"", content_type="image/jpeg", length=None, status=200):
    """Build a fake streamed requests response."""
    resp = MagicMock()
    resp.status_code = status
    resp.headers = {"Content-Type": content_type}
    if length is not None:
        resp.headers["Content-Length"] = str(length)
    resp.iter_content.return_value = [body]
    return resp


class PosterTestCase(TestCase):
    """Base with a temporary poster directory."""

    def setUp(self):
        """Set up test data."""
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        override = override_settings(CONCERT_POSTER_DIR=self.dir)
        override.enable()
        self.addCleanup(override.disable)
        self.item = Item.objects.create(
            media_id="1",
            source=Sources.EVENTIM.value,
            media_type=MediaTypes.CONCERT.value,
            title="X",
            image="",
        )


class DownloadPoster(PosterTestCase):
    """download_poster tests."""

    def download(self, url=POSTER_URL, resp=None):
        """Run download_poster with a fake HTTP response."""
        with patch.object(posters.requests, "get", return_value=resp) as get:
            return posters.download_poster(self.item, url), get

    def test_rejects_foreign_host(self):
        """Other hosts are never fetched."""
        name, get = self.download("https://evil.example/obj/mam/x.jpg")
        self.assertEqual(name, "")
        get.assert_not_called()

    def test_rejects_wrong_path_and_scheme(self):
        """Only https and /obj/ paths on www.eventim.de."""
        for url in (
            "https://www.eventim.de/other/x.jpg",
            "http://www.eventim.de/obj/mam/x.jpg",
            "https://www.eventim.de.evil.example/obj/x.jpg",
        ):
            name, get = self.download(url)
            self.assertEqual(name, "")
            get.assert_not_called()

    def test_rejects_non_image(self):
        """HTML is not stored."""
        name, _ = self.download(resp=response(b"<html>", "text/html"))
        self.assertEqual(name, "")

    def test_rejects_http_error(self):
        """A 404 is not stored."""
        name, _ = self.download(resp=response(b"", status=404))
        self.assertEqual(name, "")

    def test_rejects_too_large(self):
        """Declared or actual size over 10 MB is not stored."""
        name, _ = self.download(resp=response(b"x", length=10 * 1024 * 1024 + 1))
        self.assertEqual(name, "")
        big = response(b"x" * (10 * 1024 * 1024 + 1))
        name, _ = self.download(resp=big)
        self.assertEqual(name, "")

    def test_rejects_broken_image(self):
        """Bytes that are not an image are not stored."""
        name, _ = self.download(resp=response(b"not an image"))
        self.assertEqual(name, "")

    def test_saves_webp(self):
        """A valid image is stored as WebP at its own size."""
        name, get = self.download(resp=response(jpeg_bytes()))
        self.assertEqual(name, f"{self.item.pk}.webp")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        with Image.open(self.dir / name) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (222, 222))

    def test_poster_url(self):
        """poster_url points at the serving view."""
        self.assertEqual(posters.poster_url("5.webp"), "/media/concerts/5.webp")


class PosterView(PosterTestCase):
    """concert_poster view tests."""

    def setUp(self):
        """Set up test data."""
        super().setUp()
        (self.dir / "7.webp").write_bytes(b"RIFFxxxxWEBP")
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def test_view_requires_login(self):
        """Anonymous users are sent to the login page."""
        resp = self.client.get(reverse("concert_poster", args=["7.webp"]))
        self.assertEqual(resp.status_code, 302)

    def test_view_serves_file_with_cache_header(self):
        """Logged-in users get the file, cached for a year."""
        self.client.force_login(self.user)
        resp = self.client.get(reverse("concert_poster", args=["7.webp"]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/webp")
        self.assertIn("max-age=31536000", resp["Cache-Control"])
        self.assertIn("private", resp["Cache-Control"])

    def test_view_rejects_bad_filename(self):
        """Only <digits>.webp names are served."""
        self.client.force_login(self.user)
        for name in ("abc.webp", "7.webp.png", "..%2Fdb.sqlite3"):
            resp = self.client.get(f"/media/concerts/{name}")
            self.assertEqual(resp.status_code, 404, name)

    def test_view_missing_file(self):
        """A missing file is a 404."""
        self.client.force_login(self.user)
        resp = self.client.get(reverse("concert_poster", args=["8.webp"]))
        self.assertEqual(resp.status_code, 404)


class PosterCleanup(PosterTestCase):
    """Poster files follow their item."""

    def test_item_delete_removes_file(self):
        """Deleting the item removes the poster file."""
        event = make_event()
        path = self.dir / f"{event.item.pk}.webp"
        path.write_bytes(b"x")
        event.poster = path.name
        event.save()
        event.item.delete()
        self.assertFalse(path.exists())
