"""Tests for the concert search area."""

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from app.concerts import geo
from app.concerts import search as concert_search
from users import views as user_views


def nominatim(hits):
    """Return a fake Nominatim response."""
    resp = MagicMock()
    resp.json.return_value = hits
    return resp


ESSEN = [{"lat": "51.4556", "lon": "7.0116", "display_name": "Essen, NRW"}]


class Geo(TestCase):
    """Distance and geocoding."""

    def setUp(self):
        """Set up test data."""
        cache.clear()

    def test_distance(self):
        """Essen to Köln is about 60 km."""
        self.assertAlmostEqual(
            geo.distance_km(51.4556, 7.0116, 50.9375, 6.9603), 58, delta=3
        )

    def test_is_near_keeps_unknown_coordinates(self):
        """Results without coordinates are kept."""
        area = (51.4556, 7.0116, 150)
        self.assertTrue(geo.is_near(area, None, None))
        self.assertTrue(geo.is_near(area, 50.9375, 6.9603))
        self.assertFalse(geo.is_near(area, 52.52, 13.40))
        self.assertTrue(geo.is_near(None, 52.52, 13.40))

    def test_geocode_cached(self):
        """A place is looked up once."""
        with patch.object(geo.requests, "get", return_value=nominatim(ESSEN)) as get:
            self.assertEqual(geo.geocode("Essen")[:2], (51.4556, 7.0116))
            geo.geocode("essen")
        get.assert_called_once()

    def test_geocode_unknown(self):
        """Unknown places give None."""
        with patch.object(geo.requests, "get", return_value=nominatim([])):
            self.assertIsNone(geo.geocode("Nowhere"))


@override_settings(CONCERTS_RETIRED=False)
class AreaPreferenceAndSearch(TestCase):
    """Home city in preferences and the default filter on search."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="u",
            password="x",  # noqa: S106
        )
        self.client.force_login(self.user)

    def save_preferences(self, home, radius="150"):
        """Post the preferences form."""
        with (
            patch.object(geo.requests, "get", return_value=nominatim(ESSEN)),
            patch.object(user_views.tmdb, "watch_provider_regions", return_value=[]),
        ):
            return self.client.post(
                reverse("preferences"),
                {"concert_home": home, "concert_radius_km": radius},
            )

    def test_preferences_geocode_home(self):
        """Saving a city stores its coordinates; empty clears them."""
        self.save_preferences("Essen", "5000")
        self.user.refresh_from_db()
        self.assertEqual(self.user.concert_home, "Essen")
        self.assertEqual(self.user.concert_home_lat, 51.4556)
        self.assertEqual(self.user.concert_radius_km, 2000)
        self.save_preferences("")
        self.user.refresh_from_db()
        self.assertIsNone(self.user.concert_home_lat)

    def search(self, **params):
        """Run a concert search and return the area passed to the providers."""
        with patch.object(
            concert_search,
            "concert_search",
            return_value={
                "upcoming": {"results": [], "hidden": 0, "error": None},
                "past": {"results": [], "hidden": 0, "error": None},
            },
        ) as run:
            resp = self.client.get(
                reverse("search"), {"q": "Korn", "media_type": "concert", **params}
            )
        return resp, run.call_args.kwargs["area"]

    def test_search_uses_home_area_by_default(self):
        """The area applies unless nearby=0."""
        self.save_preferences("Essen")
        resp, area = self.search()
        self.assertEqual(area, (51.4556, 7.0116, 150))
        self.assertContains(resp, "Within 150 km of Essen")
        resp, area = self.search(nearby="0")
        self.assertIsNone(area)
        self.assertContains(resp, "Only within 150 km of Essen")

    def test_search_without_home_is_unfiltered(self):
        """Without a home city every show is listed and a hint is shown."""
        resp, area = self.search()
        self.assertIsNone(area)
        self.assertContains(resp, "Set a home city")
