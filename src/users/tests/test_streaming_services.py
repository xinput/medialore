from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

REGIONS = [("UNSET", "Disabled"), ("US", "United States"), ("NL", "Netherlands")]
NETFLIX = {
    "provider_id": 8,
    "provider_name": "Netflix",
    "image": "/n.jpg",
    "display_priority": 1,
}
DISNEY = {
    "provider_id": 337,
    "provider_name": "Disney Plus",
    "image": "/d.jpg",
    "display_priority": 2,
}
PROVIDERS = {"US": [NETFLIX, DISNEY], "NL": [NETFLIX]}


@patch("users.views.tmdb.region_providers", side_effect=lambda r: PROVIDERS.get(r, []))
@patch("users.views.tmdb.watch_provider_regions", return_value=REGIONS)
class StreamingServicesTests(TestCase):
    """Test the streaming services preference."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def post(self, region, services):
        """Post preferences with the given region and services."""
        return self.client.post(
            reverse("preferences"),
            {"watch_provider_region": region, "streaming_services": services},
        )

    def test_post_saves_ordered_ids(self, _regions, _providers):
        """Selected ids are stored in POST order."""
        self.post("US", ["337", "8"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [337, 8])

    def test_post_drops_unknown_ids(self, _regions, _providers):
        """Ids missing from the region's providers are dropped."""
        self.post("US", ["337", "999", "abc", "337"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [337])

    def test_get_hides_selector_when_region_unset(self, _regions, _providers):
        """No region shows a hint instead of the selector."""
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, "Set your region first")
        self.assertNotContains(response, 'name="streaming_services"')

    def test_get_shows_selector_when_region_set(self, _regions, _providers):
        """A set region lists its providers."""
        self.user.watch_provider_region = "US"
        self.user.save()
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, 'name="streaming_services"')
        self.assertContains(response, "Disney Plus")

    def test_region_change_keeps_valid_ids_only(self, _regions, _providers):
        """Changing region drops ids unavailable in the new region."""
        self.post("US", ["337", "8"])
        self.post("NL", ["337", "8"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [8])

    def test_unset_region_clears_services(self, _regions, _providers):
        """UNSET region stores an empty list."""
        self.post("US", ["8"])
        self.post("UNSET", ["8"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [])
