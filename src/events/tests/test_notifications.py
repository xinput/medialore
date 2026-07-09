import json
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase
from pywebpush import WebPushException

from events.models import PushSubscription
from events.notifications import deliver_notifications, send_push_to_user


class SendPushToUserTests(TestCase):
    """Tests for the Web Push delivery channel."""

    def setUp(self):
        """Create a test user with a push subscription."""
        self.user = get_user_model().objects.create_user(
            username="testuser",
            push_notifications_enabled=True,
        )
        self.subscription = PushSubscription.objects.create(
            user=self.user,
            endpoint="https://fcm.googleapis.com/fcm/send/abc123",
            p256dh="test-p256dh-key",
            auth="test-auth-key",
        )

    @patch("events.notifications.webpush")
    def test_sends_to_all_user_subscriptions(self, mock_webpush):
        """Test send_push_to_user calls webpush for each subscription."""
        sent = send_push_to_user(
            self.user,
            title="Test Title",
            body="Test Body",
            url="/",
        )

        self.assertEqual(sent, 1)
        mock_webpush.assert_called_once()
        call_kwargs = mock_webpush.call_args.kwargs
        payload = json.loads(call_kwargs["data"])
        self.assertEqual(payload["title"], "Test Title")
        self.assertEqual(payload["body"], "Test Body")

    @patch("events.notifications.webpush")
    def test_expired_subscription_is_deleted(self, mock_webpush):
        """Test a 410 response from the push service deletes the subscription."""
        mock_response = type("Response", (), {"status_code": 410})()
        mock_webpush.side_effect = WebPushException("expired", response=mock_response)

        sent = send_push_to_user(self.user, title="t", body="b", url="/")

        self.assertEqual(sent, 0)
        self.assertFalse(
            PushSubscription.objects.filter(pk=self.subscription.pk).exists(),
        )

    @patch("events.notifications.webpush")
    def test_no_subscriptions_returns_zero(self, mock_webpush):
        """Test a user with no subscriptions sends nothing."""
        self.subscription.delete()

        sent = send_push_to_user(self.user, title="t", body="b", url="/")

        self.assertEqual(sent, 0)
        mock_webpush.assert_not_called()

    @patch("events.notifications.webpush")
    def test_network_error_does_not_propagate_or_delete(self, mock_webpush):
        """Test a network error is caught and doesn't delete the subscription."""
        mock_webpush.side_effect = requests.exceptions.ConnectionError(
            "network blip",
        )

        sent = send_push_to_user(self.user, title="t", body="b", url="/")

        self.assertEqual(sent, 0)
        self.assertTrue(
            PushSubscription.objects.filter(pk=self.subscription.pk).exists(),
        )


class PushOnlyUserNotificationTests(TestCase):
    """Test that users with push enabled but no Apprise URLs still get notified."""

    @patch("events.notifications.send_push_to_user")
    def test_push_only_user_receives_push(self, mock_send_push):
        """Test deliver_notifications sends push to a user with no Apprise URLs."""
        user = get_user_model().objects.create_user(
            username="pushonly",
            notification_urls="",
            push_notifications_enabled=True,
        )

        class FakeEvent:
            item = type("Item", (), {"media_type": "movie"})()

            def __str__(self):
                return "Fake Movie"

            is_sentinel_time = True

        deliver_notifications(
            user_releases={user.id: [FakeEvent()]},
            users=get_user_model().objects.filter(id=user.id),
            title="Test",
        )

        mock_send_push.assert_called_once()
        self.assertEqual(mock_send_push.call_args.args[0], user)
