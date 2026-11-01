"""Tests for the user's order of the home sections."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Status
from app.views import dashboard
from users import views as user_views

PLANNING = Status.PLANNING.value
IN_PROGRESS = Status.IN_PROGRESS.value


class HomeSectionOrder(TestCase):
    """Saving and applying the order."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="u",
            password="x",  # noqa: S106
        )
        self.client.force_login(self.user)

    def test_default_order(self):
        """Without a saved order the default applies."""
        self.assertEqual(
            dashboard.home_section_order(self.user), list(dashboard.HOME_SECTION_ORDER)
        )

    def test_saved_order_with_unknown_and_missing_keys(self):
        """Unknown keys are dropped, missing ones follow in default order."""
        self.user.home_section_order = [PLANNING, "bogus", PLANNING]
        self.assertEqual(
            dashboard.home_section_order(self.user),
            [
                PLANNING,
                IN_PROGRESS,
                dashboard.RECENTLY_WATCHED_KEY,
            ],
        )

    def test_preferences_saves_order(self):
        """The preferences form stores the posted order."""
        order = [
            IN_PROGRESS,
            PLANNING,
            dashboard.RECENTLY_WATCHED_KEY,
        ]
        with patch.object(user_views.tmdb, "watch_provider_regions", return_value=[]):
            self.client.post(
                reverse("preferences"), {"home_section_order": [*order, "bogus"]}
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.home_section_order, order)

    def test_home_renders_sections_in_order(self):
        """Home lists its sections in the saved order."""
        self.user.home_section_order = [
            IN_PROGRESS,
            PLANNING,
            dashboard.RECENTLY_WATCHED_KEY,
        ]
        self.user.save()
        resp = self.client.get(reverse("home"))
        keys = [section["key"] for section in resp.context["home_sections"]]
        self.assertEqual(keys, self.user.home_section_order)
        self.assertContains(resp, "0 in progress · 0 planned")
