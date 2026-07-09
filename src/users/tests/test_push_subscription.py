import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from events.models import PushSubscription


class PushSubscriptionTests(TestCase):
    """Tests for browser push subscription endpoints."""

    def setUp(self):
        """Set up test user and log in."""
        self.user = get_user_model().objects.create_user(
            username="testuser",
            password="testpass123",  # noqa: S106
        )
        self.client = Client()
        self.client.login(username="testuser", password="testpass123")  # noqa: S106

    def test_subscribe_creates_push_subscription(self):
        """Test POSTing a subscription creates a PushSubscription row."""
        payload = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
            "keys": {"p256dh": "test-p256dh-key", "auth": "test-auth-key"},
        }
        response = self.client.post(
            reverse("push_subscribe"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        subscription = PushSubscription.objects.get(user=self.user)
        self.assertEqual(subscription.endpoint, payload["endpoint"])
        self.assertEqual(subscription.p256dh, "test-p256dh-key")

    def test_unsubscribe_deletes_push_subscription(self):
        """Test POSTing to unsubscribe removes the matching PushSubscription."""
        PushSubscription.objects.create(
            user=self.user,
            endpoint="https://fcm.googleapis.com/fcm/send/abc123",
            p256dh="test-p256dh-key",
            auth="test-auth-key",
        )

        response = self.client.post(
            reverse("push_unsubscribe"),
            data=json.dumps({"endpoint": "https://fcm.googleapis.com/fcm/send/abc123"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            PushSubscription.objects.filter(user=self.user).exists(),
        )
