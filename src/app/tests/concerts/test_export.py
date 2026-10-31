import datetime as dt
import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app.concerts.export import build_export, export_summary
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status


def make_item(media_id="22147185", source=Sources.EVENTIM.value):
    """Make a concert item."""
    return Item.objects.create(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.CONCERT.value,
        title="Rammstein - Europe Stadium Tour 2027",
        image="",
    )


def make_event(item, **overrides):
    """Make a concert event for the item."""
    fields = {
        "item": item,
        "date": dt.date(2027, 6, 4),
        "venue_name": "Turbinenhalle",
        "city": "Oberhausen",
        "hidden_venues": ["3bd6b8f0"],
        "setlists": {},
    }
    fields.update(overrides)
    return ConcertEvent.objects.create(**fields)


def read_zip(data):
    """Return the zip and its manifest."""
    z = zipfile.ZipFile(io.BytesIO(data))
    return z, json.loads(z.read("manifest.json"))


class ConcertExportTests(TestCase):
    """Concert export for Tunelore."""

    def setUp(self):
        """Set up users and a temporary poster directory."""
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        override = override_settings(CONCERT_POSTER_DIR=self.dir)
        override.enable()
        self.addCleanup(override.disable)
        users = get_user_model().objects
        self.user = users.create_user(username="a", password="x")  # noqa: S106
        self.other = users.create_user(username="b", password="x")  # noqa: S106

    def test_export_contains_entries_event_and_poster(self):
        """Export contains entries, event and poster."""
        item = make_item()
        make_event(item, poster="22147185.webp", tour_name="Europe Stadium Tour")
        (self.dir / "22147185.webp").write_bytes(b"RIFFwebp")
        Concert.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=8.5,
            notes="great",
        )

        data, summary = build_export(self.user)
        z, m = read_zip(data)

        self.assertEqual(m["format"], "medialore-concerts")
        self.assertEqual(m["version"], 1)
        c = m["concerts"][0]
        self.assertEqual(
            c["item"],
            {"media_id": "22147185", "source": "eventim", "title": item.title},
        )
        self.assertEqual(c["event"]["hidden_venues"], ["3bd6b8f0"])
        self.assertEqual(c["event"]["date"], "2027-06-04")
        self.assertEqual(c["event"]["tour_name"], "Europe Stadium Tour")
        self.assertNotIn("item", c["event"])
        self.assertNotIn("poster", c["event"])
        self.assertEqual(c["entries"][0]["status"], "Completed")
        self.assertEqual(c["entries"][0]["score"], 8.5)
        self.assertEqual(c["entries"][0]["notes"], "great")
        self.assertEqual(c["poster"], "posters/22147185.webp")
        self.assertEqual(z.read("posters/22147185.webp"), b"RIFFwebp")
        self.assertEqual(summary["posters"], 1)
        self.assertEqual(summary["concerts"], 1)
        self.assertEqual(summary["entries"], {"Completed": 1})

    def test_repeats_are_all_exported(self):
        """Every entry of the item is exported."""
        item = make_item()
        make_event(item)
        Concert.objects.create(item=item, user=self.user, status=Status.COMPLETED.value)
        Concert.objects.create(item=item, user=self.user, status=Status.PLANNING.value)

        data, summary = build_export(self.user)
        _, m = read_zip(data)

        self.assertEqual(len(m["concerts"]), 1)
        self.assertEqual(len(m["concerts"][0]["entries"]), 2)
        self.assertEqual(summary["entries"], {"Completed": 1, "Planning": 1})

    def test_missing_poster_file_exports_null(self):
        """A poster whose file is gone exports as null."""
        item = make_item()
        make_event(item, poster="gone.webp")
        Concert.objects.create(item=item, user=self.user)

        data, summary = build_export(self.user)
        z, m = read_zip(data)

        self.assertIsNone(m["concerts"][0]["poster"])
        self.assertEqual(summary["posters"], 0)
        self.assertEqual(summary["posters_missing"], 1)
        self.assertEqual(z.namelist(), ["manifest.json"])

    def test_item_without_event_is_skipped(self):
        """A concert item without event data is skipped and counted."""
        item = make_item()
        Concert.objects.create(item=item, user=self.user)

        data, summary = build_export(self.user)
        _, m = read_zip(data)

        self.assertEqual(m["concerts"], [])
        self.assertEqual(summary["skipped"], 1)

    def test_empty_export_is_valid(self):
        """A user without concerts gets a valid empty export."""
        data, summary = build_export(self.user)
        _, m = read_zip(data)

        self.assertEqual(m["concerts"], [])
        self.assertEqual(summary["concerts"], 0)

    def test_other_users_concerts_are_excluded(self):
        """Another user's concerts are not exported."""
        item = make_item()
        make_event(item)
        Concert.objects.create(item=item, user=self.other)

        data, _ = build_export(self.user)
        _, m = read_zip(data)

        self.assertEqual(m["concerts"], [])

    def test_summary_matches_export(self):
        """The page summary equals the summary of the export."""
        item = make_item()
        make_event(item)
        Concert.objects.create(item=item, user=self.user)

        self.assertEqual(export_summary(self.user), build_export(self.user)[1])

    def test_view_downloads_zip(self):
        """The export view downloads the zip."""
        self.client.force_login(self.user)
        response = self.client.get(reverse("export_concerts"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertRegex(
            response["Content-Disposition"],
            r'attachment; filename="medialore-concerts-\d{4}-\d{2}-\d{2}\.zip"',
        )
        read_zip(response.content)

    def test_export_page_shows_summary(self):
        """The export page shows the concert card with the summary."""
        item = make_item()
        make_event(item)
        Concert.objects.create(item=item, user=self.user)
        self.client.force_login(self.user)

        response = self.client.get(reverse("export_data"))

        self.assertContains(response, "Export concerts for Tunelore")
        self.assertContains(response, reverse("export_concerts"))
        self.assertEqual(response.context["concert_summary"]["concerts"], 1)
