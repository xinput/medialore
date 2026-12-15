"""Tests for the Wrapped page view."""

import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Item, MediaTypes, Movie, Sources, Status


class WrappedViewTests(TestCase):
    """The /wrapped page."""

    def setUp(self):
        """Create two users, log in the first and empty the cache."""
        cache.clear()
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.other = get_user_model().objects.create_user(
            username="other",
            password="12345",  # noqa: S106
        )
        self.client.login(**self.credentials)
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.addCleanup(cache.clear)

    def _movie(self, user, title, year=2025):
        item = Item.objects.create(
            media_id=title,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
        )
        end = dt.datetime(year, 3, 1, 20, tzinfo=dt.UTC)
        movie = Movie(user=user, item=item, status=Status.COMPLETED.value, end_date=end)
        movie._history_date = end
        movie.save()

    def test_anonymous_redirects_to_login(self):
        """Anonymous users are sent to the login page."""
        self.client.logout()

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_own_data(self):
        """A year with activity renders with year, data and active years."""
        self._movie(self.user, "Mine")

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/wrapped.html")
        self.assertEqual(response.context["year"], 2025)
        self.assertEqual(response.context["data"]["year"], 2025)
        self.assertEqual(response.context["active_years"], [2025])
        self.assertNotContains(response, "Nothing tracked in")

    def test_default_is_current_year(self):
        """/wrapped shows the current year."""
        response = self.client.get(reverse("wrapped"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["year"], timezone.localdate().year)

    def test_empty_year(self):
        """A year without activity shows the empty state."""
        response = self.client.get(reverse("wrapped_year", args=[2026]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing tracked in 2026 yet")

    def test_other_users_data_never_shown(self):
        """Another user's activity does not leak into this user's page."""
        self._movie(self.other, "Secret Film")

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing tracked in 2025 yet")
        self.assertNotContains(response, "Secret Film")
        self.assertEqual(response.context["active_years"], [])
        self.assertEqual(response.context["data"]["by_type"], {})

    def test_future_year_is_404(self):
        """Years after the current one do not exist."""
        response = self.client.get("/wrapped/3000")

        self.assertEqual(response.status_code, 404)

    def test_ancient_year_is_404(self):
        """Years before 1900 do not exist."""
        response = self.client.get("/wrapped/1899")

        self.assertEqual(response.status_code, 404)
