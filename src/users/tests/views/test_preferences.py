from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import MediaTypes


class PreferencesViewTests(TestCase):
    """Test the preferences view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def test_preferences_includes_animeseries_toggle(self):
        """Test the preferences page offers an animeseries toggle."""
        response = self.client.get(reverse("preferences"))

        self.assertEqual(response.status_code, 200)
        self.assertIn(MediaTypes.ANIME_SERIES.value, response.context["media_types"])

    def test_preferences_excludes_animeseason_and_animeepisode(self):
        """Test the preferences page never offers season/episode-level toggles."""
        response = self.client.get(reverse("preferences"))
        media_types = response.context["media_types"]

        self.assertNotIn(MediaTypes.ANIME_SEASON.value, media_types)
        self.assertNotIn(MediaTypes.ANIME_EPISODE.value, media_types)
        self.assertNotIn(MediaTypes.EPISODE.value, media_types)
