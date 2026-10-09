import json
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.providers import eventim, services

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


def fixture(name):
    """Fixture."""
    return json.loads((mock_path / f"eventim_search_{name}.json").read_text())


def product(**overrides):
    """Product."""
    base = {
        "productId": "99000001",
        "name": "koRn - EURO TOUR 2026",
        "attractions": [{"name": "KoRn"}, {"name": "Architects"}],
        "imageUrl": "https://www.eventim.de/obj/mam/germany/x/korn_222x222.jpg",
        "link": "https://www.eventim.de/event/korn-99000001/",
        "typeAttributes": {
            "liveEntertainment": {
                "startDate": "2026-11-14T19:00:00+01:00",
                "location": {
                    "name": "Uber Arena",
                    "city": "Berlin",
                    "geoLocation": {"latitude": 52.5, "longitude": 13.44},
                },
            }
        },
    }
    base.update(overrides)
    return base


class EventimSearch(TestCase):
    """Eventim search tests."""

    def setUp(self):
        """Set up test data."""
        cache.clear()

    def search(self, name, query):
        """Search."""
        with patch.object(services, "api_request", return_value=fixture(name)):
            return eventim.search(query, 1)

    def test_search_filters_tributes(self):
        """Search filters tributes."""
        data = self.search("rammstein", "Rammstein")
        self.assertEqual(data["results"], [])

    def test_search_drops_tribute_and_by_products(self):
        """Search drops tribute and by products."""
        titles = [r["title"] for r in self.search("korn", "Korn")["results"]]
        self.assertTrue(titles)
        for title in titles:
            self.assertNotIn("Tribute", title)
            self.assertNotIn(" by ", title)

    def test_search_area_keeps_nearby_shows(self):
        """Shows outside the home radius are hidden and counted."""
        essen = (51.4556, 7.0116, 150)
        with patch.object(services, "api_request", return_value=fixture("korn")):
            everywhere = eventim.search("Korn", 1)
            near = eventim.search("Korn", 1, area=essen)
        cities = {r["city"] for r in near["results"]}
        self.assertEqual(cities, {"Köln"})
        self.assertEqual(
            near["hidden"], len(everywhere["results"]) - len(near["results"])
        )
        self.assertEqual(everywhere["hidden"], 0)

    def test_search_dedupes_same_show(self):
        """Search dedupes same show."""
        results = self.search("korn", "Korn")["results"]
        keys = [(r["date"], r["city"]) for r in results]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(results), 6)
        self.assertTrue(all(r["title"] == "koRn - EURO TOUR 2026" for r in results))

    def test_search_festival_drops_addons(self):
        """Search festival drops addons."""
        results = self.search("festival", "Rock am Ring")["results"]
        self.assertEqual(
            [r["title"] for r in results], ["FESTIVAL TICKET - Rock am Ring 2027"]
        )

    def test_search_result_shape(self):
        """Search result shape."""
        result = self.search("korn", "Korn")["results"][0]
        self.assertEqual(result["source"], "eventim")
        self.assertEqual(result["media_type"], "concert")
        self.assertTrue(result["image"].startswith("https://www.eventim.de/obj/"))
        self.assertRegex(result["date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_search_caches_products_for_detail(self):
        """Search caches products for detail."""
        result = self.search("korn", "Korn")["results"][0]
        metadata = eventim.product(result["media_id"])
        self.assertEqual(metadata["media_id"], result["media_id"])
        self.assertEqual(metadata["concert"]["date"], result["date"])


class EventimNormalize(TestCase):
    """Eventim normalize tests."""

    def test_normalize_full(self):
        """Normalize full."""
        data = eventim.normalize(product())
        self.assertEqual(data["media_id"], "99000001")
        self.assertEqual(
            data["source_url"], "https://www.eventim.de/event/korn-99000001/"
        )
        concert = data["concert"]
        self.assertEqual(concert["date"], "2026-11-14")
        self.assertEqual(concert["time"], "19:00")
        self.assertIsNone(concert["end_date"])
        self.assertFalse(concert["is_festival"])
        self.assertEqual(concert["venue_name"], "Uber Arena")
        self.assertEqual(concert["city"], "Berlin")
        self.assertEqual(concert["country"], "")  # Eventim gives no country
        self.assertEqual(concert["lat"], 52.5)
        self.assertEqual(
            [a["name"] for a in concert["artists"]], ["KoRn", "Architects"]
        )
        self.assertTrue(concert["artists"][0]["headliner"])
        self.assertFalse(concert["artists"][1]["headliner"])
        self.assertEqual(concert["ticket_url"], data["source_url"])
        self.assertEqual(concert["poster_source_url"], product()["imageUrl"])
        self.assertEqual(concert["setlists"], {})

    def test_normalize_missing_geo_and_time(self):
        """Normalize missing geo and time."""
        raw = product()
        raw["typeAttributes"]["liveEntertainment"]["startDate"] = "2026-12-01"
        del raw["typeAttributes"]["liveEntertainment"]["location"]["geoLocation"]
        concert = eventim.normalize(raw)["concert"]
        self.assertIsNone(concert["lat"])
        self.assertIsNone(concert["lon"])
        self.assertIsNone(concert["time"])
        self.assertEqual(concert["date"], "2026-12-01")

    def test_normalize_festival_range(self):
        """Normalize festival range."""
        raw = product()
        raw["typeAttributes"]["liveEntertainment"]["startDate"] = (
            "2027-06-04T11:59:00+02:00"
        )
        raw["typeAttributes"]["liveEntertainment"]["endDate"] = (
            "2027-06-06T23:00:00+02:00"
        )
        concert = eventim.normalize(raw)["concert"]
        self.assertEqual(concert["end_date"], "2027-06-06")
        self.assertTrue(concert["is_festival"])

    def test_normalize_rejects_missing_date(self):
        """Normalize rejects missing date."""
        raw = product()
        raw["typeAttributes"]["liveEntertainment"]["startDate"] = ""
        self.assertIsNone(eventim.normalize(raw))

    def test_product_cache_miss_raises_not_found(self):
        """Product cache miss raises not found."""
        cache.clear()
        with self.assertRaises(services.ProviderAPIError) as ctx:
            eventim.product("12345678")
        self.assertEqual(ctx.exception.status_code, 404)
