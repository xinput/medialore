"""Tests for per-user release notification delivery.

Release notifications must reach every user once, even when a run is late
or a delivery fails.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import Anime, Item, MediaTypes, Sources, Status
from events.models import Event, NotificationDelivery, PushSubscription
from events.notifications import send_releases


class ReleaseDeliveryTests(TestCase):
    """send_releases delivers each release to each user exactly once."""

    def setUp(self):
        """Create two users tracking an anime with a fresh release."""
        metadata = patch(
            "app.providers.services.get_media_metadata",
            return_value={"max_progress": 12, "details": {}},
        )
        metadata.start()
        self.addCleanup(metadata.stop)

        self.credentials = {
            "username": "alice",
            "password": "12345",
            "notification_urls": "https://example.com/alice",
        }
        self.alice = get_user_model().objects.create_user(**self.credentials)
        self.credentials = {
            "username": "bob",
            "password": "12345",
            "notification_urls": "https://example.com/bob",
        }
        self.bob = get_user_model().objects.create_user(**self.credentials)
        self.item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Test Anime",
            image="http://example.com/anime.jpg",
        )
        for user in (self.alice, self.bob):
            Anime.objects.create(
                item=self.item,
                user=user,
                status=Status.IN_PROGRESS.value,
            )
        self.event = Event.objects.create(
            item=self.item,
            content_number=5,
            datetime=timezone.now() - timedelta(minutes=10),
        )

        allowed = patch(
            "events.notifications.allowed_notification_urls",
            side_effect=lambda _user, urls: urls,
        )
        allowed.start()
        self.addCleanup(allowed.stop)

    def _send(self, works_for):
        """Run send_releases; Apprise succeeds only for users in works_for."""
        sent_to = []

        def fake_send(user, _urls, _title, _body):
            ok = user in works_for
            if ok:
                sent_to.append(user.username)
            return ok

        with patch(
            "events.notifications.send_user_notification",
            side_effect=fake_send,
        ):
            send_releases()
        self.event.refresh_from_db()
        return sent_to

    def test_release_older_than_thirty_minutes_is_still_sent(self):
        """A run delayed behind a long task must not skip the release."""
        self.event.datetime = timezone.now() - timedelta(hours=2)
        self.event.save()

        sent_to = self._send(works_for={self.alice, self.bob})

        self.assertCountEqual(sent_to, ["alice", "bob"])
        self.assertTrue(self.event.notification_sent)

    def test_release_older_than_a_day_is_not_sent(self):
        """Old releases are not announced late."""
        self.event.datetime = timezone.now() - timedelta(days=2)
        self.event.save()

        sent_to = self._send(works_for={self.alice, self.bob})

        self.assertEqual(sent_to, [])

    def test_failed_delivery_leaves_event_pending(self):
        """An event stays pending while a user has not received it."""
        self._send(works_for={self.alice})

        self.assertFalse(self.event.notification_sent)

    def test_retry_only_goes_to_users_who_missed_it(self):
        """Users already served are not notified twice."""
        first = self._send(works_for={self.alice})
        second = self._send(works_for={self.alice, self.bob})

        self.assertEqual(first, ["alice"])
        self.assertEqual(second, ["bob"])
        self.assertTrue(self.event.notification_sent)
        self.assertEqual(
            NotificationDelivery.objects.filter(event=self.event).count(),
            2,
        )

    def test_failed_push_with_a_registered_device_leaves_event_pending(self):
        """A failed Web Push counts as a failed delivery."""
        get_user_model().objects.filter(pk=self.bob.pk).update(
            notification_urls="",
            push_notifications_enabled=True,
        )
        PushSubscription.objects.create(
            user=self.bob,
            endpoint="https://push.example.com/bob",
            p256dh="key",
            auth="auth",
        )

        with patch("events.notifications.send_push_to_user", return_value=0):
            self._send(works_for={self.alice})

        self.assertFalse(self.event.notification_sent)
        self.assertFalse(
            NotificationDelivery.objects.filter(user=self.bob).exists(),
        )
