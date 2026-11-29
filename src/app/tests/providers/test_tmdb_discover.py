from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.providers import tmdb

API = "app.providers.tmdb.services.api_request"


def _tv(i, pop):
    return {"id": i, "name": f"tv{i}", "poster_path": f"/t{i}.jpg", "popularity": pop}


def _movie(i, pop):
    return {"id": i, "title": f"m{i}", "poster_path": None, "popularity": pop}


class DiscoverPopularTests(TestCase):
    """Test discover_popular."""

    def setUp(self):
        """Clear cache."""
        cache.clear()

    def tearDown(self):
        """Clear cache."""
        cache.clear()

    def test_discover_params(self):
        """Both calls carry provider, region, monetization and sort params."""
        with patch(API, return_value={"results": []}) as mock:
            tmdb.discover_popular(8, "DE")
        self.assertEqual(mock.call_count, 2)
        urls = sorted(c.args[2] for c in mock.call_args_list)
        self.assertTrue(urls[0].endswith("/discover/movie"))
        self.assertTrue(urls[1].endswith("/discover/tv"))
        for call in mock.call_args_list:
            params = call.kwargs["params"]
            self.assertEqual(params["with_watch_providers"], "8")
            self.assertEqual(params["watch_region"], "DE")
            self.assertEqual(
                params["with_watch_monetization_types"],
                "flatrate|free",
            )
            self.assertEqual(params["sort_by"], "popularity.desc")

    def test_discover_interleaves_by_popularity_and_caps_20(self):
        """Items merge by popularity desc and are capped at 20."""
        tv = [_tv(i, 100 - 2 * i) for i in range(20)]  # even offsets
        movies = [_movie(1000 + i, 99 - 2 * i) for i in range(20)]  # odd offsets

        def fake(_source, _method, url, params=None):  # noqa: ARG001
            return {"results": tv if url.endswith("/tv") else movies}

        with patch(API, side_effect=fake):
            result = tmdb.discover_popular(8, "DE")
        self.assertEqual(len(result), 20)
        pops = [r["popularity"] for r in result]
        self.assertEqual(pops, sorted(pops, reverse=True))
        self.assertEqual(result[0]["media_id"], 0)
        self.assertEqual(result[0]["media_type"], "tv")
        self.assertEqual(result[1]["media_id"], 1000)
        self.assertEqual(result[1]["media_type"], "movie")
        self.assertEqual(
            set(result[0]),
            {"media_id", "source", "media_type", "title", "image", "popularity"},
        )
        self.assertEqual(result[0]["source"], "tmdb")
        self.assertEqual(result[0]["title"], "tv0")

    def test_discover_cached(self):
        """A second call makes no request."""
        with patch(API, return_value={"results": [_tv(1, 5.0)]}) as mock:
            first = tmdb.discover_popular(8, "DE")
            second = tmdb.discover_popular(8, "DE")
        self.assertEqual(mock.call_count, 2)
        self.assertEqual(first, second)


class RegionProvidersTests(TestCase):
    """Test region_providers."""

    def setUp(self):
        """Clear cache."""
        cache.clear()

    def tearDown(self):
        """Clear cache."""
        cache.clear()

    def test_region_providers_merges_and_sorts(self):
        """TV and movie lists merge by id and sort by display_priority."""
        tv = {
            "results": [
                {
                    "provider_id": 8,
                    "provider_name": "Netflix",
                    "logo_path": "/n.jpg",
                    "display_priority": 5,
                },
                {
                    "provider_id": 337,
                    "provider_name": "Disney Plus",
                    "logo_path": "/d.jpg",
                    "display_priority": 1,
                },
            ],
        }
        movie = {
            "results": [
                {
                    "provider_id": 8,
                    "provider_name": "Netflix",
                    "logo_path": "/n.jpg",
                    "display_priority": 5,
                },
                {
                    "provider_id": 9,
                    "provider_name": "Prime Video",
                    "logo_path": None,
                    "display_priority": 3,
                },
            ],
        }

        def fake(_source, _method, url, params=None):
            self.assertEqual(params["watch_region"], "DE")
            return tv if url.endswith("/watch/providers/tv") else movie

        with patch(API, side_effect=fake) as mock:
            result = tmdb.region_providers("DE")
            again = tmdb.region_providers("DE")
        self.assertEqual([p["provider_id"] for p in result], [337, 9, 8])
        self.assertEqual(result[0]["provider_name"], "Disney Plus")
        self.assertEqual(result[0]["image"], tmdb.get_image_url("/d.jpg"))
        self.assertEqual(result[0]["display_priority"], 1)
        self.assertEqual(again, result)
        self.assertEqual(mock.call_count, 2)
