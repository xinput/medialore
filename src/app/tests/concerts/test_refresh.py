"""Tests for the weekly Eventim refresh."""

import copy
import datetime
from unittest.mock import patch

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app import tasks
from app.concerts import refresh
from app.models import Concert, Status, UserMessage
from app.providers import eventim, services
from app.tests.concerts.test_eventim import product
from app.tests.concerts.test_snapshot import eventim_metadata
from app.tests.concerts.test_sync import make_event
from events.models import Event


def future(days):
    """Return a date in the future."""
    return timezone.localdate() + datetime.timedelta(days=days)


class RefreshEvent(TestCase):
    """refresh_event rules."""

    def setUp(self):
        """Set up test data."""
        users = get_user_model().objects
        self.planner = users.create_user(username="a", password="x")  # noqa: S106
        self.done = users.create_user(username="b", password="x")  # noqa: S106
        self.event = make_event(
            date=datetime.date(2027, 6, 4),
            time=datetime.time(19, 0),
            venue_name="Uber Arena",
            city="Berlin",
            media_id="22147185",
            poster_source_url="https://www.eventim.de/obj/mam/x.jpg",
            lat=52.5,
            lon=13.44,
            ticket_url="https://www.eventim.de/event/x-22147185/",
        )
        Concert.objects.create(
            item=self.event.item, user=self.planner, status=Status.PLANNING.value
        )
        Concert.objects.create(
            item=self.event.item, user=self.done, status=Status.COMPLETED.value
        )
        self.metadata = eventim_metadata()
        self.metadata["concert"].update(venue_name="Uber Arena", city="Berlin")
        patcher = patch.object(refresh, "download_poster", return_value="")
        self.download = patcher.start()
        self.addCleanup(patcher.stop)

    def run_refresh(self, found):
        """Refresh with a patched Eventim lookup."""
        kwargs = (
            {"side_effect": found}
            if isinstance(found, Exception)
            else {"return_value": found}
        )
        with patch.object(eventim, "find_product", **kwargs):
            return refresh.refresh_event(self.event)

    def test_date_change_updates_and_messages(self):
        """A moved show updates the snapshot, calendar and Planning users."""
        Event.objects.create(item=self.event.item, datetime=self.event.starts_at())
        moved = copy.deepcopy(self.metadata)
        moved["concert"].update(date="2027-06-05", time="20:00")
        self.assertEqual(self.run_refresh(moved), ["date", "time"])
        self.event.refresh_from_db()
        self.assertEqual(self.event.date, datetime.date(2027, 6, 5))
        messages = UserMessage.objects.filter(user=self.planner)
        self.assertEqual(messages.count(), 1)
        self.assertIn("now Sat, 2027-06-05 · 20:00", messages.get().message)
        self.assertFalse(UserMessage.objects.filter(user=self.done).exists())
        self.assertEqual(
            Event.objects.get(item=self.event.item).datetime, self.event.starts_at()
        )

    def test_unchanged_product_no_message(self):
        """Nothing changed: no message."""
        self.assertEqual(self.run_refresh(copy.deepcopy(self.metadata)), [])
        self.assertFalse(UserMessage.objects.exists())

    def test_missing_product_marks_unlisted(self):
        """Gone from Eventim: badge, no status change; back again: badge gone."""
        self.run_refresh(None)
        self.event.refresh_from_db()
        self.assertFalse(self.event.eventim_listed)
        self.assertEqual(
            Concert.objects.get(user=self.planner).status, Status.PLANNING.value
        )
        self.run_refresh(copy.deepcopy(self.metadata))
        self.event.refresh_from_db()
        self.assertTrue(self.event.eventim_listed)

    def test_outage_keeps_listed(self):
        """An Eventim outage is not a delisting."""
        self.run_refresh(services.ProviderAPIError("eventim", None, "down"))
        self.event.refresh_from_db()
        self.assertTrue(self.event.eventim_listed)

    def test_poster_retry(self):
        """A missing poster is downloaded again."""
        self.download.return_value = "9.webp"
        self.run_refresh(copy.deepcopy(self.metadata))
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, "9.webp")
        self.assertEqual(self.event.item.image, "/media/concerts/9.webp")

    def test_badge_shown(self):
        """The detail page shows the unlisted badge."""
        self.event.eventim_listed = False
        self.event.date = future(10)
        self.event.save()
        self.client.force_login(self.planner)
        item = self.event.item
        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": item.source,
                    "media_type": "concert",
                    "media_id": item.media_id,
                    "title": "x",
                },
            )
        )
        self.assertContains(response, "No longer listed on Eventim")


class FindProduct(TestCase):
    """eventim.find_product."""

    def test_find_product_matches_id_only(self):
        """A same-title product with another id is not ours."""
        other = product(productId="11111111")
        with patch.object(eventim, "_fetch_products", return_value=[other]):
            self.assertIsNone(eventim.find_product("22147185", "koRn - EURO TOUR 2026"))
        ours = product(productId="22147185")
        with patch.object(eventim, "_fetch_products", return_value=[other, ours]):
            found = eventim.find_product("22147185", "koRn - EURO TOUR 2026")
        self.assertEqual(found["media_id"], "22147185")


class WeeklyTask(TestCase):
    """Refresh Eventim concerts task."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106

    def tracked(self, media_id, days, status=Status.PLANNING.value, source="eventim"):
        """Create a tracked event."""
        event = make_event(media_id=media_id, date=future(days), source=source)
        Concert.objects.create(item=event.item, user=self.user, status=status)
        return event

    def test_events_to_refresh(self):
        """Future Eventim events with a Planning user only."""
        keep = self.tracked("1", 5)
        self.tracked("2", -5)
        self.tracked("3", 5, status=Status.DROPPED.value)
        self.tracked("4_2027-01-01", 5, source="setlistfm")
        self.assertEqual(list(refresh.events_to_refresh(timezone.localdate())), [keep])

    def test_task_continues_after_error(self):
        """One failing event does not stop the run."""
        self.tracked("1", 5)
        self.tracked("2", 6)
        with patch.object(
            refresh,
            "refresh_event",
            side_effect=[requests.RequestException("boom"), ["date"]],
        ) as refresh_event:
            self.assertEqual(tasks.refresh_eventim_concerts(), 1)
        self.assertEqual(refresh_event.call_count, 2)

    def test_beat_entry(self):
        """The task runs weekly."""
        entry = settings.CELERY_BEAT_SCHEDULE["refresh_eventim_concerts"]
        self.assertEqual(entry["task"], "Refresh Eventim concerts")
