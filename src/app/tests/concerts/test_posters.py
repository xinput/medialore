"""Tests for concert poster storage and serving."""

import io
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from app.concerts import posters
from app.models import Concert, Item, MediaTypes, Sources, Status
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


def png_bytes(size):
    """Return a PNG of the given size."""
    buffer = io.BytesIO()
    Image.new("RGB", size, "blue").save(buffer, "PNG")
    return buffer.getvalue()


class PosterUpload(PosterTestCase):
    """Uploading your own poster."""

    def setUp(self):
        """Set up test data."""
        super().setUp()
        self.event = make_event()
        self.item = self.event.item
        users = get_user_model().objects
        self.user = users.create_user(username="a", password="x")  # noqa: S106
        self.other = users.create_user(username="b", password="x")  # noqa: S106
        Concert.objects.create(
            item=self.item, user=self.user, status=Status.PLANNING.value
        )
        self.client.force_login(self.user)

    def upload(self, content, name="poster.png", content_type="image/png"):
        """POST a poster file."""
        return self.client.post(
            reverse("concert_poster_upload", args=[self.item.pk]),
            {"poster": SimpleUploadedFile(name, content, content_type=content_type)},
        )

    def test_upload_resizes_to_1200(self):
        """Large images are scaled to 1200 px on the long side."""
        self.upload(png_bytes((3000, 2000)))
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, f"{self.item.pk}.webp")
        with Image.open(self.dir / self.event.poster) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (1200, 800))

    def test_upload_rejects_non_image(self):
        """Text is not an image."""
        self.upload(b"hello", "x.txt", "text/plain")
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, "")

    def test_upload_rejects_decompression_bomb(self):
        """An image with too many pixels is refused, not a server error."""
        with patch.object(Image, "MAX_IMAGE_PIXELS", 100):
            response = self.upload(png_bytes((300, 300)))
        self.assertEqual(response.status_code, 302)
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, "")

    def test_upload_rejects_over_10mb(self):
        """Files over 10 MB are refused."""
        self.upload(b"x" * (10 * 1024 * 1024 + 1))
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, "")

    def test_upload_replaces_existing_file_and_item_image(self):
        """A new upload overwrites the old poster and sets the item image."""
        self.upload(png_bytes((300, 300)))
        self.upload(png_bytes((400, 600)))
        self.event.refresh_from_db()
        self.item.refresh_from_db()
        with Image.open(self.dir / self.event.poster) as image:
            self.assertEqual(image.size, (400, 600))
        self.assertRegex(
            self.item.image, rf"^/media/concerts/{self.item.pk}\.webp\?v=\d+$"
        )

    def test_upload_requires_tracking(self):
        """Users who do not track the concert get a 404."""
        self.client.force_login(self.other)
        self.assertEqual(self.upload(png_bytes((10, 10))).status_code, 404)
