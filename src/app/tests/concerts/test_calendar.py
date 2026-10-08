"""Tests for concerts in the calendar and notifications."""

import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import Concert, Item, Status
from app.providers import services
from app.tests.concerts.test_sync import make_event
from events import notifications
from events.calendar import main as calendar_main
from events.calendar.selectors import get_items_to_process
from events.models import Event


class ConcertCalendar(TestCase):
    """Calendar events built from the snapshot."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.event = make_event(
            date=datetime.date(2027, 6, 4), time=datetime.time(19, 0)
        )
        Concert.objects.create(
            item=self.event.item, user=self.user, status=Status.PLANNING.value
        )

    def fetch(self):
        """Run the calendar pipeline for the concert without provider calls."""
        error = services.ProviderAPIError("eventim", None, "no calls")
        with patch.object(services, "get_media_metadata", side_effect=error):
            calendar_main.fetch_releases(items_to_process=[self.event.item])

    def test_fetch_releases_creates_concert_event(self):
        """One calendar event at the show's start."""
        self.fetch()
        event = Event.objects.get(item=self.event.item)
        self.assertEqual(event.datetime, self.event.starts_at())
        self.assertIsNone(event.content_number)

    def test_date_change_moves_event(self):
        """A new date moves the existing calendar event."""
        self.fetch()
        self.event.date = datetime.date(2027, 6, 5)
        self.event.save()
        self.fetch()
        events = Event.objects.filter(item=self.event.item)
        self.assertEqual(events.count(), 1)
        self.assertEqual(events.get().datetime, self.event.starts_at())

    def test_selector_includes_concerts(self):
        """Tracked concerts are picked up by the calendar reload."""
        self.assertIn(self.event.item, list(get_items_to_process(self.user)))

    def test_status_change_refreshes_calendar(self):
        """Changing a concert's status refreshes its calendar entry."""
        concert = Concert.objects.get(item=self.event.item)
        concert.status = Status.COMPLETED.value
        with patch.object(Item, "fetch_releases") as fetch:
            concert.save()
        fetch.assert_called_once_with(delay=True)


class ConcertNotifications(TestCase):
    """Release pushes and the daily digest."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="a",
            password="x",  # noqa: S106
            push_notifications_enabled=True,
            release_notifications_enabled=True,
            daily_digest_enabled=True,
        )
        self.event = make_event()
        Concert.objects.create(
            item=self.event.item, user=self.user, status=Status.PLANNING.value
        )

    def test_send_releases_skips_concerts(self):
        """No "new release" push when a concert starts."""
        calendar_event = Event.objects.create(
            item=self.event.item,
            datetime=timezone.now() - datetime.timedelta(minutes=10),
        )
        with patch.object(notifications, "send_notifications") as send:
            notifications.send_releases()
        for call in send.call_args_list:
            self.assertNotIn(calendar_event, list(call.kwargs["events"]))
        calendar_event.refresh_from_db()
        self.assertFalse(calendar_event.notification_sent)

    def test_daily_digest_includes_concerts(self):
        """Today's concerts are in the daily digest."""
        calendar_event = Event.objects.create(
            item=self.event.item,
            datetime=timezone.localtime().replace(hour=23, minute=0),
        )
        with patch.object(
            notifications,
            "send_notifications",
            return_value={"event_count": 1, "event_ids": []},
        ) as send:
            notifications.send_daily_digest()
        self.assertIn(calendar_event, list(send.call_args.kwargs["events"]))
