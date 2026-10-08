"""Tests for the setlist.fm attended-concerts importer."""

import copy
import datetime
import json
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from app.concerts import sync
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status
from app.providers import setlistfm
from integrations.imports import setlistfm as importer_module

FIXTURE = json.loads(
    (
        Path(__file__).resolve().parents[3]
        / "app/tests/mock_data/setlistfm_attended.json"
    ).read_text()
)
# 16 shows on page 1, page 2: one festival (3 stages), one more act of the
# last page-1 show, one new show.
EXPECTED_CONCERTS = 18


@override_settings(SETLISTFM_API="test-key")
class SetlistfmImport(TestCase):
    """Importer behaviour."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.pages = copy.deepcopy(FIXTURE)
        patcher = patch.object(setlistfm, "attended", side_effect=self.attended)
        self.attended_mock = patcher.start()
        self.addCleanup(patcher.stop)

    def attended(self, username, page):  # noqa: ARG002
        """Serve the fixture pages."""
        return self.pages.get(f"page{page}", {})

    def run_import(self, mode="new"):
        """Run the importer."""
        return importer_module.importer("example-user", self.user, mode)

    def test_imports_normal_shows(self):
        """Every attended show becomes a Completed concert dated to the show."""
        counts, warnings = self.run_import()
        self.assertEqual(counts, {MediaTypes.CONCERT.value: EXPECTED_CONCERTS})
        self.assertEqual(warnings, "")
        concerts = Concert.objects.filter(user=self.user)
        self.assertEqual(concerts.count(), EXPECTED_CONCERTS)
        for concert in concerts:
            self.assertEqual(concert.status, Status.COMPLETED.value)
            self.assertEqual(concert.end_date, concert.item.concert_event.starts_at())
        essen = ConcertEvent.objects.get(item__media_id="3bd634e0_2023-09-23")
        self.assertEqual(
            set(essen.setlists), {"The Narrator", "Our Mirage", "Annisokay"}
        )

    def test_pages_until_total(self):
        """Both pages are read."""
        self.run_import()
        self.assertEqual([c.args[1] for c in self.attended_mock.call_args_list], [1, 2])

    def test_festival_grouped(self):
        """Stages of one festival day become one concert, no extra lookups."""
        with (
            patch.object(setlistfm, "festival_day") as festival_day,
            patch.object(sync, "sync_event") as sync_event,
        ):
            self.run_import()
        festival_day.assert_not_called()
        sync_event.assert_not_called()
        festivals = ConcertEvent.objects.filter(is_festival=True)
        self.assertEqual(festivals.count(), 1)
        self.assertEqual(len(festivals.get().setlists), 3)

    def test_skips_existing_new_mode(self):
        """A second run and shows tracked via Eventim are not duplicated."""
        self.run_import()
        counts, _ = self.run_import()
        self.assertEqual(counts, {MediaTypes.CONCERT.value: 0})
        self.assertEqual(
            Concert.objects.filter(user=self.user).count(), EXPECTED_CONCERTS
        )

    def test_skips_show_tracked_from_eventim(self):
        """Same date and city as a tracked Eventim concert: skipped with a warning."""
        item = Item.objects.create(
            media_id="999",
            source=Sources.EVENTIM.value,
            media_type=MediaTypes.CONCERT.value,
            title="Bad Omens",
            image="",
        )
        ConcertEvent.objects.create(
            item=item,
            date=datetime.date(2024, 1, 28),
            venue_name="Palladium",
            city="Köln",
        )
        ConcertEvent.objects.filter(item=item).update(city="Cologne")
        Concert.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
        counts, warnings = self.run_import()
        self.assertEqual(counts, {MediaTypes.CONCERT.value: EXPECTED_CONCERTS - 1})
        self.assertIn("already tracked", warnings)

    def test_overwrite_mode_replaces(self):
        """Overwrite refreshes setlists of existing concerts without duplicates."""
        self.run_import()
        first = self.pages["page1"]["setlist"][0]
        first["sets"] = {"set": [{"song": [{"name": "Only Song"}]}]}
        first["lastUpdated"] = "2030-01-01T00:00:00.000+0000"
        self.run_import(mode="overwrite")
        self.assertEqual(
            Concert.objects.filter(user=self.user).count(), EXPECTED_CONCERTS
        )
        event = ConcertEvent.objects.get(
            item__media_id=f"{first['venue']['id']}_2024-03-09"
        )
        songs = event.setlists[first["artist"]["name"]]["sets"][0]["songs"]
        self.assertEqual([s["name"] for s in songs], ["Only Song"])

    def test_unknown_user(self):
        """Unknown setlist.fm user: warning, nothing imported."""
        self.pages = {}
        counts, warnings = self.run_import()
        self.assertEqual(counts, {MediaTypes.CONCERT.value: 0})
        self.assertIn("setlist.fm user example-user not found", warnings)
