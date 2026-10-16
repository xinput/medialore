"""Bad webhook bodies get a 400, not a 500."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse


class BadWebhookPayloadTests(TestCase):
    """Jellyfin, Plex, Emby and Seerr answer 400 for bodies they cannot use."""

    def setUp(self):
        """Create a user with a webhook token."""
        self.client = Client()
        get_user_model().objects.create_user(username="u", token="test-token")  # noqa: S106

    def url(self, name):
        """Return the webhook URL of a media server."""
        return reverse(name, kwargs={"token": "test-token"})

    def test_body_not_json(self):
        """Non-JSON bodies are refused."""
        cases = [
            ("jellyfin_webhook", {"data": "not json", "content_type": "text/plain"}),
            ("seerr_webhook", {"data": "{", "content_type": "application/json"}),
            ("plex_webhook", {"data": {"payload": "not json"}}),
            ("emby_webhook", {"data": {"data": "not json"}}),
        ]
        for name, kwargs in cases:
            with self.subTest(name=name):
                response = self.client.post(self.url(name), **kwargs)
                self.assertEqual(response.status_code, 400)

    def test_body_not_an_object(self):
        """A JSON list or string is refused."""
        response = self.client.post(
            self.url("jellyfin_webhook"), data="[1, 2]", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)

    def test_partial_plex_payload(self):
        """A Plex payload without Account is refused instead of a KeyError."""
        response = self.client.post(
            self.url("plex_webhook"),
            data={"payload": '{"event": "media.scrobble", "Metadata": {}}'},
        )
        self.assertEqual(response.status_code, 400)
