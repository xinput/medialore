"""Tests for the combined concert search."""

import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from app.concerts import search as concert_search
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status
from app.providers import eventim, services, setlistfm


def page(results, number=1, total_pages=1):
    """Build a provider search response."""
    return {
        "page": number,
        "total_pages": total_pages,
        "total_results": len(results),
        "results": results,
    }


UPCOMING = [
    {
        "media_id": "21400046",
        "source": "eventim",
        "media_type": "concert",
        "title": "koRn - EURO TOUR 2026",
        "image": "https://www.eventim.de/obj/x.jpg",
        "date": "2026-11-14",
        "city": "Berlin",
    }
]
PAST = [
    {
        "media_id": "4bd78fbe_2024-07-31",
        "source": "setlistfm",
        "media_type": "concert",
        "title": "Rammstein @ Veltins-Arena",
        "image": "https://example.com/none.svg",
        "date": "2024-07-31",
        "city": "Gelsenkirchen",
    }
]


class ConcertSearchTests(TestCase):
    """concert_search tests."""

    def setUp(self):
        """Set up test data."""
        cache.clear()

    def test_both_sections(self):
        """Both providers fill their section."""
        with (
            patch.object(eventim, "search", return_value=page(UPCOMING)),
            patch.object(setlistfm, "search", return_value=page(PAST)) as past,
        ):
            data = concert_search.concert_search("Korn", 1, 2, year=2024, city="Berlin")
        self.assertEqual(data["upcoming"]["results"], UPCOMING)
        self.assertEqual(data["past"]["results"], PAST)
        self.assertIsNone(data["upcoming"]["error"])
        past.assert_called_once_with("Korn", 2, year=2024, city="Berlin", area=None)

    def test_area_passed_to_both_unless_city_typed(self):
        """The home area limits both sections; a typed city replaces it for past."""
        area = (51.45, 7.01, 150)
        with (
            patch.object(eventim, "search", return_value=page(UPCOMING)) as up,
            patch.object(setlistfm, "search", return_value=page(PAST)) as past,
        ):
            concert_search.concert_search("Korn", 1, 1, area=area)
            concert_search.concert_search("Korn", 1, 1, city="Berlin", area=area)
        self.assertEqual(up.call_args_list[0].kwargs["area"], area)
        self.assertEqual(past.call_args_list[0].kwargs["area"], area)
        self.assertIsNone(past.call_args_list[1].kwargs["area"])

    def test_one_provider_down(self):
        """A failing provider leaves the other section intact."""
        error = services.ProviderAPIError(Sources.SETLISTFM.value, None, "down")
        with (
            patch.object(eventim, "search", return_value=page(UPCOMING)),
            patch.object(setlistfm, "search", side_effect=error),
        ):
            data = concert_search.concert_search("Korn", 1, 1)
        self.assertEqual(data["upcoming"]["results"], UPCOMING)
        self.assertEqual(data["past"]["results"], [])
        self.assertIn("setlist.fm", data["past"]["error"])

    def test_subtitle(self):
        """Results get a date and city line."""
        with (
            patch.object(eventim, "search", return_value=page(list(UPCOMING))),
            patch.object(setlistfm, "search", return_value=page([])),
        ):
            data = concert_search.concert_search("Korn", 1, 1)
        self.assertEqual(
            data["upcoming"]["results"][0]["subtitle"], "Sat 14 Nov 2026 · Berlin"
        )


@override_settings(CONCERTS_RETIRED=False)
class ConcertSearchView(TestCase):
    """Search page with media_type=concert."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def get(self, params):
        """Run the search view with patched providers."""
        with (
            patch.object(eventim, "search", return_value=page(list(UPCOMING))),
            patch.object(setlistfm, "search", return_value=page(list(PAST))),
        ):
            return self.client.get(reverse("search"), params)

    def test_view_renders_sections(self):
        """Both section headings and results are shown."""
        response = self.get({"media_type": "concert", "q": "Rammstein"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upcoming")
        self.assertContains(response, "Past")
        self.assertContains(response, "koRn - EURO TOUR 2026")
        self.assertContains(response, "Rammstein @ Veltins-Arena")
        self.assertContains(response, "setlist.fm")

    def test_view_marks_tracked_across_sources(self):
        """A concert tracked via Eventim shows as tracked in Past results."""
        item = Item.objects.create(
            media_id="111",
            source=Sources.EVENTIM.value,
            media_type=MediaTypes.CONCERT.value,
            title="Rammstein - Stadium Tour",
            image="",
        )
        ConcertEvent.objects.create(
            item=item,
            date=dt.date(2024, 7, 31),
            venue_name="Arena AufSchalke",
            city="GELSENKIRCHEN",
        )
        Concert.objects.create(item=item, user=self.user, status=Status.COMPLETED.value)
        response = self.get({"media_type": "concert", "q": "Rammstein"})
        past = response.context["sections"]["past"]["results"]
        self.assertIsNotNone(past[0]["media"])
        self.assertEqual(past[0]["media"].item, item)

    def test_filters_only_for_concert(self):
        """Year and city inputs only show for concerts."""
        response = self.get({"media_type": "concert", "q": "Rammstein"})
        self.assertContains(response, 'name="year"')
        self.assertContains(response, 'name="city"')
        with patch.object(services, "search", return_value=page([])):
            response = self.client.get(
                reverse("search"), {"media_type": "movie", "q": "x"}
            )
        self.assertNotContains(response, 'name="city"')

    def test_services_search_dispatches_concert_source(self):
        """services.search picks the provider by source."""
        with (
            patch.object(eventim, "search", return_value=page(UPCOMING)) as up,
            patch.object(setlistfm, "search", return_value=page(PAST)) as past,
        ):
            services.search("concert", "Korn", 1, Sources.EVENTIM.value)
            services.search("concert", "Korn", 1, Sources.SETLISTFM.value)
        up.assert_called_once()
        past.assert_called_once()
