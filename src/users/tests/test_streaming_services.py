from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.providers.services import ProviderAPIError

REGIONS = [
    ("UNSET", "Disabled"),
    ("", "Disabled"),
    ("US", "United States"),
    ("NL", "Netherlands"),
]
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
            {
                "watch_provider_region": region,
                "streaming_services": services,
                "streaming_services_present": "1",
            },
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

    def test_get_disabled_region_treated_as_unset(self, _regions, providers):
        """Region "" (Disabled) shows the hint and never asks TMDB."""
        self.user.watch_provider_region = ""
        self.user.save()
        response = self.client.get(reverse("preferences"))
        providers.assert_not_called()
        self.assertContains(response, "Set your region first")
        self.assertNotContains(response, "unavailable right now")
        self.assertNotContains(response, 'name="streaming_services"')

    def test_disabled_region_clears_services(self, _regions, providers):
        """Saving region "" stores an empty list without asking TMDB."""
        self.post("US", ["8"])
        providers.reset_mock()
        self.post("", ["8"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.watch_provider_region, "")
        self.assertEqual(self.user.streaming_services, [])
        providers.assert_not_called()

    def test_get_shows_selector_when_region_set(self, _regions, _providers):
        """A set region lists its providers."""
        self.user.watch_provider_region = "US"
        self.user.save()
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, 'name="streaming_services"')
        self.assertContains(response, "Disney Plus")

    def test_get_shows_summary_and_popup_button(self, _regions, _providers):
        """The page lists chosen services and hides the full list in a popup."""
        self.user.watch_provider_region = "US"
        self.user.streaming_services = [337]
        self.user.save()
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, "data-streaming-open")
        self.assertContains(response, "Choose services")
        self.assertEqual(response.context["selected_streaming_names"], ["Disney Plus"])
        self.assertContains(response, 'x-show="open"')

    def test_get_summary_when_none_chosen(self, _regions, _providers):
        """With no services chosen the summary says so."""
        self.user.watch_provider_region = "US"
        self.user.save()
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, "None chosen yet.")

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

    def test_get_provider_error_shows_unavailable(self, _regions, providers):
        """A TMDB error still renders the page with an unavailable hint."""
        self.user.watch_provider_region = "US"
        self.user.save()
        providers.side_effect = ProviderAPIError("TMDB", Exception("boom"))
        response = self.client.get(reverse("preferences"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "unavailable right now")
        self.assertNotContains(response, 'name="streaming_services"')

    def test_get_empty_providers_shows_unavailable(self, _regions, providers):
        """A set region with no providers is not told to set the region."""
        self.user.watch_provider_region = "US"
        self.user.save()
        providers.side_effect = None
        providers.return_value = []
        response = self.client.get(reverse("preferences"))
        self.assertContains(response, "unavailable right now")
        self.assertNotContains(response, "Set your region first")

    def test_post_without_marker_keeps_saved(self, _regions, _providers):
        """Posting without the selector leaves saved services alone."""
        self.post("US", ["337", "8"])
        self.client.post(reverse("preferences"), {"watch_provider_region": "US"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [337, 8])

    def test_post_with_marker_provider_error_keeps_saved(self, _regions, providers):
        """A TMDB error during POST leaves saved services alone."""
        self.post("US", ["337", "8"])
        providers.side_effect = ProviderAPIError("TMDB", Exception("boom"))
        response = self.post("US", ["8"])
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.streaming_services, [337, 8])
