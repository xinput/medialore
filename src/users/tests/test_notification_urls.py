"""Tests for the SSRF guard on Apprise notification URLs."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from users.forms import NotificationSettingsForm
from users.notification_urls import allowed_notification_urls, is_internal_url

RESOLVE = "users.notification_urls._resolve_ips"


class IsInternalUrlTests(TestCase):
    """is_internal_url only flags user-chosen hosts with non-public addresses."""

    def test_ip_literals(self):
        """Private, loopback and link-local literals are internal."""
        for url in (
            "form://169.254.169.254/latest",
            "json://127.0.0.1:6379/",
            "gotify://192.168.1.2/token",
            "ntfys://10.0.0.5/topic",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_internal_url(url))

    def test_name_resolving_to_private_address(self):
        """A container name such as redis resolves to a private address."""
        with mock.patch(RESOLVE, return_value=["172.18.0.3"]):
            self.assertTrue(is_internal_url("json://redis:6379/"))

    def test_public_host(self):
        """A host with only public addresses passes."""
        with mock.patch(RESOLVE, return_value=["159.203.148.75"]):
            self.assertFalse(is_internal_url("ntfy://ntfy.sh/topic"))

    def test_unresolvable_host(self):
        """A name that does not resolve cannot be reached and passes."""
        with mock.patch(RESOLVE, return_value=[]):
            self.assertFalse(is_internal_url("ntfy://mytopic"))

    def test_fixed_api_services_are_not_checked(self):
        """Telegram and Discord hosts are tokens, not network targets."""
        with mock.patch(RESOLVE) as resolve:
            self.assertFalse(is_internal_url("tgram://123456789:ABCdef/12345"))
            self.assertFalse(is_internal_url("discord://webhook_id/webhook_token"))
        resolve.assert_not_called()


class AllowedNotificationUrlsTests(TestCase):
    """Regular users lose internal URLs, superusers keep them."""

    def setUp(self):
        """Create a regular user and a superuser."""
        model = get_user_model()
        self.user = model.objects.create_user(username="user", password="x")  # noqa: S106
        self.admin = model.objects.create_superuser(username="admin", password="x")  # noqa: S106
        self.urls = ["json://127.0.0.1:6379/", "discord://webhook_id/webhook_token"]

    def test_regular_user(self):
        """The internal URL is dropped."""
        self.assertEqual(
            allowed_notification_urls(self.user, self.urls),
            ["discord://webhook_id/webhook_token"],
        )

    def test_superuser(self):
        """A superuser may notify internal hosts."""
        self.assertEqual(allowed_notification_urls(self.admin, self.urls), self.urls)

    def test_form_rejects_internal_url_for_regular_user(self):
        """The settings form refuses to save an internal URL."""
        form = NotificationSettingsForm(
            data={"notification_urls": "json://127.0.0.1:6379/"},
            instance=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("internal address", str(form.errors))

    def test_form_accepts_internal_url_for_superuser(self):
        """The settings form accepts an internal URL from a superuser."""
        form = NotificationSettingsForm(
            data={"notification_urls": "json://127.0.0.1:6379/"},
            instance=self.admin,
        )
        form.is_valid()
        self.assertNotIn("notification_urls", form.errors)
