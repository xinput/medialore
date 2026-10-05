import base64

from django.core.management import call_command
from django.test import TestCase, override_settings

from events import vapid
from events.models import VapidKeys


def _decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@override_settings(VAPID_PUBLIC_KEY="", VAPID_PRIVATE_KEY="")
class VapidKeysTests(TestCase):
    """Tests for the stored VAPID key pair used by Web Push."""

    def test_keys_are_generated_once_and_reused(self):
        """Test the first call creates a key pair that later calls return."""
        first = vapid.get_vapid_keys()
        second = vapid.get_vapid_keys()

        self.assertEqual(first, second)
        self.assertEqual(VapidKeys.objects.count(), 1)

    def test_generated_keys_have_web_push_format(self):
        """Test the public key is an uncompressed P-256 point, private 32 bytes."""
        public_key, private_key = vapid.get_vapid_keys()

        self.assertEqual(len(_decode(public_key)), 65)
        self.assertEqual(_decode(public_key)[0], 4)
        self.assertEqual(len(_decode(private_key)), 32)

    @override_settings(VAPID_PUBLIC_KEY="env-public", VAPID_PRIVATE_KEY="env-private")
    def test_environment_keys_take_precedence(self):
        """Test keys set in the environment are used and nothing is stored."""
        self.assertEqual(vapid.get_vapid_keys(), ("env-public", "env-private"))
        self.assertEqual(VapidKeys.objects.count(), 0)

    def test_ensure_command_creates_keys(self):
        """Test the startup command creates the key pair when none exists."""
        call_command("ensure_vapid_keys")

        self.assertEqual(VapidKeys.objects.count(), 1)

    @override_settings(VAPID_SUBJECT="", BASE_URL="https://tracker.example.org/app")
    def test_subject_defaults_to_https_base_url_origin(self):
        """Test the JWT subject uses the app's own origin when none is set."""
        self.assertEqual(vapid.get_vapid_subject(), "https://tracker.example.org")

    @override_settings(VAPID_SUBJECT="", BASE_URL=None)
    def test_subject_falls_back_to_mailto(self):
        """Test a subject is always present, since push services require one."""
        self.assertTrue(vapid.get_vapid_subject().startswith("mailto:"))

    @override_settings(VAPID_SUBJECT="mailto:me@example.org")
    def test_explicit_subject_is_kept(self):
        """Test an explicit VAPID_SUBJECT wins."""
        self.assertEqual(vapid.get_vapid_subject(), "mailto:me@example.org")
