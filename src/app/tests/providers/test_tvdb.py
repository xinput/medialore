import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from datetime import time as dt_time
from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings

from app.providers import services, tvdb


class TVDBProviderTests(TestCase):
    """Tests for TVDB provider helpers."""

    @override_settings(TVDB_API="test-tvdb-key", TVDB_PIN="")
    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_access_token_logs_in_and_caches_token(
        self,
        mock_api_request,
        mock_cache,
    ):
        """Test TVDB login returns and caches a bearer token."""
        mock_cache.get.return_value = None
        mock_api_request.return_value = {
            "data": {
                "token": "test-token",
            },
        }

        result = tvdb.get_access_token()

        self.assertEqual(result, "test-token")
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "POST",
            f"{tvdb.BASE_URL}/login",
            params={"apikey": "test-tvdb-key"},
        )
        mock_cache.set.assert_called_once_with(
            tvdb.ACCESS_TOKEN_CACHE_KEY,
            "test-token",
            tvdb.ACCESS_TOKEN_TIMEOUT,
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_episode_by_id_queries_episode_endpoint(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test TVDB episode lookup returns normalized episode metadata."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": {
                "id": 12345,
                "seriesId": 74796,
                "seasonNumber": 2,
                "number": 2,
            },
        }

        result = tvdb.episode_by_id(12345)

        self.assertEqual(
            result,
            {
                "episode_id": 12345,
                "series_id": 74796,
                "season_number": 2,
                "episode_number": 2,
            },
        )
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/episodes/12345",
            headers={"Authorization": "Bearer test-token"},
        )
        mock_cache.set.assert_called_once_with(
            "tvdb_episode_12345",
            {
                "episode_id": 12345,
                "series_id": 74796,
                "season_number": 2,
                "episode_number": 2,
            },
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_tmdb_id_queries_extended_series_endpoint(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test TVDB extended series lookup returns the TMDB remote ID."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": {
                "remoteIds": [
                    {
                        "id": "tt35668375",
                        "type": 2,
                        "sourceName": "IMDB",
                    },
                    {
                        "id": "283657",
                        "type": 12,
                        "sourceName": "TheMovieDB.com",
                    },
                ],
            },
        }

        result = tvdb.series_tmdb_id(459821)

        self.assertEqual(result, "283657")
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/459821/extended",
            headers={"Authorization": "Bearer test-token"},
        )
        mock_cache.set.assert_called_once_with(
            "tvdb_series_tmdb_id_459821",
            "283657",
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_air_time_uses_country_timezone(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test the series airsTime is paired with its country's timezone."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": {"airsTime": "21:00", "originalCountry": "usa"},
        }

        result = tvdb.series_air_time(426606)

        expected = {"time": dt_time(21, 0), "timezone": "America/New_York"}
        self.assertEqual(result, expected)
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/426606/extended",
            headers={"Authorization": "Bearer test-token"},
        )
        mock_cache.set.assert_called_once_with(
            "tvdb_series_air_time_426606",
            expected,
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_air_time_returns_none_for_unknown_country(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test a series from an unmapped country gets no air time."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": {"airsTime": "21:00", "originalCountry": "xyz"},
        }

        self.assertIsNone(tvdb.series_air_time(1))
        mock_cache.set.assert_called_once_with("tvdb_series_air_time_1", {})

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_air_time_cached_miss_returns_none(
        self,
        mock_api_request,
        mock_cache,
    ):
        """Test a cached miss returns None without a request."""
        mock_cache.get.return_value = {}

        self.assertIsNone(tvdb.series_air_time(1))
        mock_api_request.assert_not_called()

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_translation_returns_requested_language(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test get_translation returns the requested language's name and overview."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": {
                "name": "My Hero Academia",
                "overview": "A hero story.",
                "language": "eng",
            },
        }

        result = tvdb.get_translation("series", 305074, "eng")

        self.assertEqual(
            result,
            {"name": "My Hero Academia", "overview": "A hero story."},
        )
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/305074/translations/eng",
            headers={"Authorization": "Bearer test-token"},
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_translation_falls_back_to_english(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test get_translation falls back to English when language 404s."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"

        not_found_response = MagicMock(status_code=404)
        not_found_error = requests.exceptions.HTTPError(response=not_found_response)
        mock_api_request.side_effect = [
            not_found_error,
            {
                "data": {
                    "name": "My Hero Academia",
                    "overview": "A hero story.",
                    "language": "eng",
                }
            },
        ]

        result = tvdb.get_translation("series", 305074, "deu")

        self.assertEqual(
            result,
            {"name": "My Hero Academia", "overview": "A hero story."},
        )
        self.assertEqual(mock_api_request.call_count, 2)
        mock_api_request.assert_any_call(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/305074/translations/deu",
            headers={"Authorization": "Bearer test-token"},
        )
        mock_api_request.assert_any_call(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/305074/translations/eng",
            headers={"Authorization": "Bearer test-token"},
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_translation_returns_empty_when_nothing_found(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test get_translation returns Nones when no translation found."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"

        not_found_response = MagicMock(status_code=404)
        not_found_error = requests.exceptions.HTTPError(response=not_found_response)
        mock_api_request.side_effect = [not_found_error, not_found_error]

        result = tvdb.get_translation("series", 305074, "deu")

        self.assertEqual(result, {"name": None, "overview": None})

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_translation_uses_cache_on_second_call(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test get_translation reads from cache on second call."""
        mock_cache.get.return_value = {
            "name": "Cached Name",
            "overview": "Cached overview.",
        }

        result = tvdb.get_translation("series", 305074, "eng")

        self.assertEqual(
            result,
            {"name": "Cached Name", "overview": "Cached overview."},
        )
        mock_api_request.assert_not_called()
        mock_get_access_token.assert_not_called()

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_search_returns_formatted_results(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test TVDB search returns formatted results using embedded translations."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": [
                {
                    "tvdb_id": "305074",
                    "name": "僕のヒーローアカデミア",
                    "image_url": "https://artworks.thetvdb.com/banners/posters/305074-5.jpg",
                    "translations": {
                        "eng": "My Hero Academia",
                        "deu": "My Hero Academia",
                    },
                },
            ],
            "links": {"total_items": 1, "page_size": 50},
        }

        with self.settings(TMDB_LANG="eng"):
            result = tvdb.search("My Hero Academia", 1)

        self.assertEqual(
            result["results"],
            [
                {
                    "media_id": "305074",
                    "source": tvdb.Sources.TVDB.value,
                    "media_type": tvdb.MediaTypes.ANIME_SERIES.value,
                    "title": "My Hero Academia",
                    "image": "https://artworks.thetvdb.com/banners/posters/305074-5.jpg",
                },
            ],
        )
        self.assertEqual(result["total_results"], 1)
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/search",
            params={"query": "My Hero Academia", "type": "series", "page": 0},
            headers={"Authorization": "Bearer test-token"},
        )

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_search_falls_back_to_native_name_when_no_translation(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test TVDB search falls back to native name when no translation found."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": [
                {
                    "tvdb_id": "1",
                    "name": "Native Name",
                    "image_url": None,
                    "translations": {},
                },
            ],
            "links": {"total_items": 1, "page_size": 50},
        }

        with self.settings(TMDB_LANG="deu"):
            result = tvdb.search("native", 1)

        self.assertEqual(result["results"][0]["title"], "Native Name")
        self.assertEqual(result["results"][0]["image"], settings.IMG_NONE)

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_search_maps_page_to_zero_indexed(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test TVDB search converts 1-indexed page to 0-indexed page."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.return_value = {
            "data": [],
            "links": {"total_items": 0, "page_size": 50},
        }

        tvdb.search("nothing", 3)

        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/search",
            params={"query": "nothing", "type": "series", "page": 2},
            headers={"Authorization": "Bearer test-token"},
        )

    def test_get_genres_returns_names(self):
        """Test get_genres extracts genre names."""
        genres = [{"id": 1, "name": "Action"}, {"id": 2, "name": "Anime"}]
        self.assertEqual(tvdb.get_genres(genres), ["Action", "Anime"])

    def test_get_genres_returns_none_when_empty(self):
        """Test get_genres returns None for an empty/missing list."""
        self.assertIsNone(tvdb.get_genres(None))
        self.assertIsNone(tvdb.get_genres([]))

    def test_get_studios_filters_by_company_type(self):
        """Test get_studios only returns companies typed as Studio."""
        companies = [
            {"name": "Nippon TV", "companyType": {"companyTypeName": "Network"}},
            {"name": "BONES", "companyType": {"companyTypeName": "Studio"}},
        ]
        self.assertEqual(tvdb.get_studios(companies), ["BONES"])

    def test_get_studios_returns_none_when_no_studios(self):
        """Test get_studios returns None when no company is typed as Studio."""
        companies = [
            {"name": "Nippon TV", "companyType": {"companyTypeName": "Network"}}
        ]
        self.assertIsNone(tvdb.get_studios(companies))

    def test_get_country_uppercases_code(self):
        """Test get_country uppercases the TVDB original country code."""
        self.assertEqual(tvdb.get_country("jpn"), "JPN")

    def test_get_country_returns_none_when_missing(self):
        """Test get_country returns None when no country code is set."""
        self.assertIsNone(tvdb.get_country(None))
        self.assertIsNone(tvdb.get_country(""))

    def test_get_languages_wraps_code_in_list(self):
        """Test get_languages wraps the original language code in a list."""
        self.assertEqual(tvdb.get_languages("jpn"), ["JPN"])

    def test_get_languages_returns_none_when_missing(self):
        """Test get_languages returns None when no language code is set."""
        self.assertIsNone(tvdb.get_languages(None))
        self.assertIsNone(tvdb.get_languages(""))

    def test_get_runtime_uses_first_episode_with_a_runtime(self):
        """Test get_runtime picks the first episode that has a runtime set."""
        episodes = [
            {"runtime": None},
            {"runtime": 24},
            {"runtime": 25},
        ]
        self.assertEqual(tvdb.get_runtime(episodes), "24m")

    def test_get_runtime_returns_none_when_no_episode_has_runtime(self):
        """Test get_runtime returns None when no episode has a runtime."""
        self.assertIsNone(tvdb.get_runtime([{"runtime": None}]))
        self.assertIsNone(tvdb.get_runtime([]))

    def test_get_external_links_extracts_known_remote_ids(self):
        """Test get_external_links builds IMDb/TMDB links from remote IDs."""
        remote_ids = [
            {"id": "tt35668375", "type": 2, "sourceName": "IMDB"},
            {"id": "85937", "type": 12, "sourceName": "TheMovieDB.com"},
            {"id": "12345", "type": 99, "sourceName": "Some Other Site"},
        ]
        self.assertEqual(
            tvdb.get_external_links(remote_ids),
            {
                "IMDb": "https://www.imdb.com/title/tt35668375/",
                "TMDB": "https://www.themoviedb.org/tv/85937",
            },
        )

    def test_get_external_links_returns_empty_dict_when_missing(self):
        """Test get_external_links returns an empty dict for no/empty remote IDs."""
        self.assertEqual(tvdb.get_external_links(None), {})
        self.assertEqual(tvdb.get_external_links([]), {})

    def test_get_official_seasons_filters_season_type(self):
        """Test get_official_seasons keeps only official-order seasons."""
        seasons = [
            {"number": 0, "type": {"type": "official"}},
            {"number": 1, "type": {"type": "official"}},
            {"number": 1, "type": {"type": "dvd"}},
            {"number": 1, "type": {"type": "absolute"}},
        ]
        result = tvdb.get_official_seasons(seasons)
        self.assertEqual([s["number"] for s in result], [0, 1])

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_series_episodes_follows_pagination(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
    ):
        """Test get_series_episodes follows the links.next URL across pages."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_api_request.side_effect = [
            {
                "data": {"episodes": [{"id": 1, "seasonNumber": 1, "number": 1}]},
                "links": {
                    "next": "https://api4.thetvdb.com/v4/series/1/episodes/official?page=1"
                },
            },
            {
                "data": {"episodes": [{"id": 2, "seasonNumber": 1, "number": 2}]},
                "links": {"next": None},
            },
        ]

        result = tvdb.get_series_episodes(1)

        self.assertEqual([episode["id"] for episode in result], [1, 2])
        self.assertEqual(mock_api_request.call_count, 2)
        mock_cache.set.assert_called_once_with("tvdb_series_episodes_1", result)

    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_get_series_episodes_uses_cache_on_second_call(
        self,
        mock_api_request,
        mock_get_access_token,  # noqa: ARG002
        mock_cache,
    ):
        """Test get_series_episodes uses cache on second call."""
        mock_cache.get.return_value = [{"id": 1, "seasonNumber": 1, "number": 1}]

        result = tvdb.get_series_episodes(1)

        self.assertEqual(result, [{"id": 1, "seasonNumber": 1, "number": 1}])
        mock_api_request.assert_not_called()

    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.get_series_episodes")
    def test_get_released_episode_count_never_fetches_translations(
        self,
        mock_get_series_episodes,
        mock_get_translation,
    ):
        """Test released-episode counting never calls get_translation.

        This is a regression guard: counting released episodes for the home
        page used to go through series_with_seasons(), which fetches a
        translation per episode - N blocking TVDB calls on every home page
        load. That caused gunicorn WORKER TIMEOUT crashes when the calls
        piled up past the worker timeout. This must stay a pure local filter
        over the already-cached raw episode list.
        """
        mock_get_series_episodes.return_value = [
            {"seasonNumber": 1, "number": 1, "aired": "2024-01-01"},
            {"seasonNumber": 1, "number": 2, "aired": "2024-01-08"},
            {"seasonNumber": 1, "number": 3, "aired": "2099-01-01"},
            {"seasonNumber": 2, "number": 1, "aired": "2024-01-01"},
        ]

        count = tvdb.get_released_episode_count(
            "600",
            1,
            date(2024, 6, 1),
        )

        self.assertEqual(count, 2)
        mock_get_translation.assert_not_called()

    @patch("app.providers.tvdb.get_series_episodes")
    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_returns_full_metadata(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
        mock_get_translation,
        mock_get_series_episodes,
    ):
        """Test series() shapes a full TVDB extended response correctly."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_get_translation.return_value = {
            "name": "My Hero Academia",
            "overview": "A hero story.",
        }
        mock_get_series_episodes.return_value = [
            {"seasonNumber": 0, "number": 1, "aired": "2015-04-06"},
            {
                "seasonNumber": 1,
                "number": 1,
                "aired": "2016-04-03",
                "runtime": 24,
            },
            {"seasonNumber": 1, "number": 2, "aired": "2016-04-10"},
        ]
        mock_api_request.return_value = {
            "data": {
                "id": 305074,
                "name": "Native Name",
                "slug": "my-hero-academia",
                "image": "https://artworks.thetvdb.com/banners/posters/305074-11.jpg",
                "artworks": [
                    {
                        "type": 3,
                        "image": "https://artworks.thetvdb.com/banners/fanart/original/305074-1.jpg",
                        "score": 100,
                    },
                ],
                "overview": "Native overview.",
                "firstAired": "2016-04-03",
                "lastAired": "2024-09-30",
                "originalCountry": "jpn",
                "originalLanguage": "jpn",
                "genres": [
                    {"id": 1, "name": "Action"},
                    {"id": 2, "name": "Anime"},
                ],
                "status": {"id": 2, "name": "Ended"},
                "companies": [
                    {
                        "name": "BONES",
                        "companyType": {"companyTypeName": "Studio"},
                    }
                ],
                "remoteIds": [
                    {"id": "tt35668375", "type": 2, "sourceName": "IMDB"},
                    {"id": "85937", "type": 12, "sourceName": "TheMovieDB.com"},
                ],
                "seasons": [
                    {
                        "number": 0,
                        "type": {"type": "official"},
                        "image": "s0.jpg",
                    },
                    {
                        "number": 1,
                        "type": {"type": "official"},
                        "image": "s1.jpg",
                    },
                    {
                        "number": 1,
                        "type": {"type": "dvd"},
                        "image": "dvd.jpg",
                    },
                ],
            },
        }

        result = tvdb.series(305074)

        self.assertEqual(result["title"], "My Hero Academia")
        self.assertEqual(
            result["backdrop"],
            "https://artworks.thetvdb.com/banners/fanart/original/305074-1.jpg",
        )
        self.assertEqual(result["synopsis"], "A hero story.")
        self.assertEqual(result["genres"], ["Action", "Anime"])
        self.assertEqual(
            result["details"],
            {
                "first_air_date": "2016-04-03",
                "last_air_date": "2024-09-30",
                "status": "Ended",
                "seasons": 1,
                "episodes": 2,
                "runtime": "24m",
                "studios": ["BONES"],
                "country": "JPN",
                "languages": ["JPN"],
            },
        )
        self.assertEqual(
            result["external_links"],
            {
                "IMDb": "https://www.imdb.com/title/tt35668375/",
                "TMDB": "https://www.themoviedb.org/tv/85937",
            },
        )
        self.assertEqual(result["max_progress"], 2)  # season 0 (specials) excluded
        self.assertEqual(result["media_type"], tvdb.MediaTypes.ANIME_SERIES.value)
        self.assertEqual(
            result["related"]["seasons"],
            [
                {
                    "source": tvdb.Sources.TVDB.value,
                    "media_type": tvdb.MediaTypes.ANIME_SEASON.value,
                    "media_id": 305074,
                    "title": "My Hero Academia",
                    "season_title": "Specials",
                    "season_number": 0,
                    "image": "s0.jpg",
                    "first_air_date": "2015-04-06",
                    "max_progress": 1,
                },
                {
                    "source": tvdb.Sources.TVDB.value,
                    "media_type": tvdb.MediaTypes.ANIME_SEASON.value,
                    "media_id": 305074,
                    "title": "My Hero Academia",
                    "season_title": "Season 1",
                    "season_number": 1,
                    "image": "s1.jpg",
                    "first_air_date": "2016-04-03",
                    "max_progress": 2,
                },
            ],
        )
        mock_api_request.assert_called_once_with(
            tvdb.PROVIDER,
            "GET",
            f"{tvdb.BASE_URL}/series/305074/extended",
            params={"meta": "translations"},
            headers={"Authorization": "Bearer test-token"},
        )

    @patch("app.providers.tvdb.get_series_episodes")
    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_handles_sparse_data(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
        mock_get_translation,
        mock_get_series_episodes,
    ):
        """Test series() defaults gracefully when optional fields are missing."""
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_get_translation.return_value = {"name": None, "overview": None}
        mock_get_series_episodes.return_value = []
        mock_api_request.return_value = {
            "data": {
                "id": 0,
                "name": "Unknown Example",
                "image": None,
                "overview": "",
                "genres": [],
                "status": None,
                "companies": [],
                "seasons": [],
            },
        }

        result = tvdb.series(0)

        self.assertEqual(result["title"], "Unknown Example")
        self.assertEqual(result["image"], settings.IMG_NONE)
        self.assertEqual(result["synopsis"], "No synopsis available.")
        self.assertIsNone(result["genres"])
        self.assertEqual(
            result["details"],
            {
                "first_air_date": None,
                "last_air_date": None,
                "status": None,
                "seasons": 0,
                "episodes": 0,
                "runtime": None,
                "studios": None,
                "country": None,
                "languages": None,
            },
        )
        self.assertEqual(result["external_links"], {})
        self.assertEqual(result["max_progress"], 0)
        self.assertEqual(result["media_type"], tvdb.MediaTypes.ANIME_SERIES.value)
        self.assertEqual(result["related"]["seasons"], [])

    @patch("app.providers.tvdb.get_series_episodes")
    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.cache")
    @patch("app.providers.tvdb.get_access_token")
    @patch("app.providers.tvdb.services.api_request")
    def test_series_season_without_image_uses_series_poster(
        self,
        mock_api_request,
        mock_get_access_token,
        mock_cache,
        mock_get_translation,
        mock_get_series_episodes,
    ):
        """Test a season with no TVDB artwork falls back to the series poster.

        Fool Night (TVDB 479566) has a series poster, but its season 1 has
        ``"image": null``, so the season showed the placeholder.
        """
        mock_cache.get.return_value = None
        mock_get_access_token.return_value = "test-token"
        mock_get_translation.return_value = {"name": "Fool Night", "overview": None}
        mock_get_series_episodes.return_value = []
        mock_api_request.return_value = {
            "data": {
                "id": 479566,
                "name": "フールナイト",
                "image": "series-poster.jpg",
                "seasons": [
                    {"number": 0, "type": {"type": "official"}, "image": None},
                    {"number": 1, "type": {"type": "official"}, "image": None},
                    {"number": 2, "type": {"type": "official"}, "image": "s2.jpg"},
                ],
            },
        }

        result = tvdb.series(479566)

        self.assertEqual(
            [season["image"] for season in result["related"]["seasons"]],
            ["series-poster.jpg", "series-poster.jpg", "s2.jpg"],
        )

    @patch("app.providers.tvdb.series")
    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.get_series_episodes")
    def test_series_with_seasons_builds_episode_list(
        self,
        mock_get_series_episodes,
        mock_get_translation,
        mock_series,
    ):
        """Test series_with_seasons builds per-season episode list with translations."""
        mock_series.return_value = {
            "title": "My Hero Academia",
            "synopsis": "A hero story.",
            "genres": ["Action", "Anime"],
            "backdrop": "https://artworks.thetvdb.com/backgrounds/b.jpg",
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "s1.jpg"},
                    {"season_number": 2, "image": "s2.jpg"},
                ],
            },
        }
        mock_get_series_episodes.return_value = [
            {
                "id": 1,
                "seasonNumber": 1,
                "number": 1,
                "aired": "2016-04-03",
                "image": "ep1.jpg",
                "name": "Native 1",
                "overview": "Native overview 1.",
                "runtime": 24,
            },
            {
                "id": 2,
                "seasonNumber": 1,
                "number": 2,
                "aired": "2016-04-10",
                "image": "ep2.jpg",
                "name": "Native 2",
                "overview": "Native overview 2.",
                "runtime": 24,
            },
            {
                "id": 3,
                "seasonNumber": 2,
                "number": 1,
                "aired": "2017-04-01",
                "image": "ep3.jpg",
                "name": "Native 3",
                "overview": "Native overview 3.",
                "runtime": 24,
            },
        ]
        translations = {
            1: {"name": "Origin", "overview": "English overview 1."},
            2: {"name": None, "overview": None},
        }
        mock_get_translation.side_effect = lambda _resource, episode_id, _lang: (
            translations[episode_id]
        )

        with self.settings(TMDB_LANG="eng"):
            result = tvdb.series_with_seasons(305074, [1])

        self.assertEqual(result["related"], mock_series.return_value["related"])
        season = result["season/1"]
        self.assertEqual(season["title"], "My Hero Academia")
        self.assertEqual(season["season_title"], "Season 1")
        self.assertEqual(season["first_air_date"], "2016-04-03")
        self.assertEqual(season["synopsis"], "A hero story.")
        self.assertEqual(season["genres"], ["Action", "Anime"])
        self.assertEqual(season["media_type"], tvdb.MediaTypes.ANIME_SEASON.value)
        self.assertEqual(season["image"], "s1.jpg")
        self.assertEqual(
            season["backdrop"],
            "https://artworks.thetvdb.com/backgrounds/b.jpg",
        )
        self.assertEqual(season["max_progress"], 2)
        self.assertEqual(
            season["episodes"],
            [
                {
                    "media_id": 305074,
                    "media_type": tvdb.MediaTypes.ANIME_EPISODE.value,
                    "source": tvdb.Sources.TVDB.value,
                    "season_number": 1,
                    "episode_number": 1,
                    "air_date": "2016-04-03",
                    "image": "ep1.jpg",
                    "title": "Origin",
                    "overview": "English overview 1.",
                    "runtime": 24,
                },
                {
                    "media_id": 305074,
                    "media_type": tvdb.MediaTypes.ANIME_EPISODE.value,
                    "source": tvdb.Sources.TVDB.value,
                    "season_number": 1,
                    "episode_number": 2,
                    "air_date": "2016-04-10",
                    "image": "ep2.jpg",
                    "title": "Native 2",
                    "overview": "Native overview 2.",
                    "runtime": 24,
                },
            ],
        )

    @patch("app.providers.tvdb.series")
    @patch("app.providers.tvdb.get_translation")
    @patch("app.providers.tvdb.get_series_episodes")
    def test_series_with_seasons_handles_missing_series_data(
        self,
        mock_get_series_episodes,
        mock_get_translation,
        mock_series,
    ):
        """Test series_with_seasons defaults gracefully when series() returns None."""
        mock_series.return_value = None
        mock_get_series_episodes.return_value = []
        mock_get_translation.return_value = {"name": None, "overview": None}

        result = tvdb.series_with_seasons(0, [1])

        season = result["season/1"]
        self.assertIsNone(season["title"])
        self.assertEqual(season["season_title"], "Season 1")
        self.assertIsNone(season["first_air_date"])
        self.assertIsNone(season["synopsis"])
        self.assertIsNone(season["genres"])
        self.assertEqual(season["image"], settings.IMG_NONE)
        self.assertEqual(season["backdrop"], "")
        self.assertEqual(season["episodes"], [])

    def test_series_with_seasons_returns_empty_for_no_seasons_requested(self):
        """Test series_with_seasons short-circuits when given no season numbers."""
        self.assertEqual(tvdb.series_with_seasons(305074, []), {})

    @patch("app.providers.tvdb.series_with_seasons")
    def test_episode_returns_episode_metadata(self, mock_series_with_seasons):
        """Test episode() finds and returns the matching episode."""
        mock_series_with_seasons.return_value = {
            "season/1": {
                "title": "My Hero Academia",
                "episodes": [
                    {"episode_number": 1, "title": "Origin", "image": "ep1.jpg"},
                    {"episode_number": 2, "title": "Hero", "image": "ep2.jpg"},
                ],
            },
        }

        result = tvdb.episode(305074, 1, 2)

        self.assertEqual(
            result,
            {"title": "My Hero Academia", "episode_title": "Hero", "image": "ep2.jpg"},
        )
        mock_series_with_seasons.assert_called_once_with(305074, [1])

    @patch("app.providers.tvdb.series_with_seasons")
    def test_episode_raises_when_episode_not_found(self, mock_series_with_seasons):
        """Test episode() raises ProviderAPIError when episode number doesn't exist."""
        mock_series_with_seasons.return_value = {
            "season/1": {"title": "My Hero Academia", "episodes": []},
        }

        with self.assertRaises(services.ProviderAPIError):
            tvdb.episode(305074, 1, 99)

    @patch("app.providers.tvdb.series_with_seasons")
    def test_episode_raises_when_season_not_found(self, mock_series_with_seasons):
        """Test episode() raises ProviderAPIError when season doesn't exist."""
        mock_series_with_seasons.return_value = {}

        with self.assertRaises(services.ProviderAPIError):
            tvdb.episode(305074, 99, 1)

    def test_process_episodes_adds_history_and_splits_runtime(self):
        """Test process_episodes adds watch history and splits runtime into two keys."""
        season_metadata = {
            "episodes": [
                {
                    "media_id": 305074,
                    "media_type": tvdb.MediaTypes.ANIME_EPISODE.value,
                    "source": tvdb.Sources.TVDB.value,
                    "season_number": 1,
                    "episode_number": 1,
                    "air_date": "2016-04-03",
                    "image": "ep1.jpg",
                    "title": "Origin",
                    "overview": "Overview 1.",
                    "runtime": 90,
                },
                {
                    "media_id": 305074,
                    "media_type": tvdb.MediaTypes.ANIME_EPISODE.value,
                    "source": tvdb.Sources.TVDB.value,
                    "season_number": 1,
                    "episode_number": 2,
                    "air_date": "2016-04-10",
                    "image": "ep2.jpg",
                    "title": "Hero",
                    "overview": "Overview 2.",
                    "runtime": 24,
                },
            ],
        }
        watched_episode = MagicMock()
        watched_episode.item.episode_number = 1

        result = tvdb.process_episodes(season_metadata, [watched_episode])

        self.assertEqual(result[0]["history"], [watched_episode])
        self.assertEqual(result[0]["runtime"], "1h 30m")
        self.assertEqual(result[0]["runtime_minutes"], 90)
        self.assertEqual(result[1]["history"], [])
        self.assertEqual(result[1]["runtime"], "24m")
        self.assertEqual(result[1]["runtime_minutes"], 24)
        # Every other key is passed through unchanged
        self.assertEqual(result[0]["title"], "Origin")
        self.assertEqual(result[0]["media_type"], tvdb.MediaTypes.ANIME_EPISODE.value)


class ToTvdbLangCandidatesTests(TestCase):
    """Test to_tvdb_lang_candidates's ISO 639-1 -> TVDB 3-letter candidates."""

    def test_german_yields_both_iso_639_2_forms(self):
        """Test the user-reported case: German yields both "deu" and "ger"."""
        self.assertEqual(tvdb.to_tvdb_lang_candidates("de"), ("deu", "ger"))

    def test_single_candidate_languages(self):
        """Test languages with only one ISO 639-2 form yield a single-item tuple."""
        self.assertEqual(tvdb.to_tvdb_lang_candidates("ja"), ("jpn",))
        self.assertEqual(tvdb.to_tvdb_lang_candidates("es"), ("spa",))

    def test_unmapped_code_passes_through(self):
        """Test an unmapped code is returned as-is, not dropped/errored."""
        self.assertEqual(tvdb.to_tvdb_lang_candidates("xx"), ("xx",))

    def test_already_three_letter_code_passes_through(self):
        """Test an already-3-letter code (e.g. DEFAULT_TRANSLATION_LANG) is a no-op."""
        self.assertEqual(tvdb.to_tvdb_lang_candidates("eng"), ("eng",))


class GetSearchResultTitleTests(TestCase):
    """Test get_search_result_title's multi-candidate translation lookup."""

    def test_falls_back_across_iso_639_2_forms(self):
        """Test a translation keyed under the B-form ("ger") is still found."""
        result = {
            "name": "English Fallback Name",
            "translations": {"ger": "Deutscher Titel"},
        }
        self.assertEqual(tvdb.get_search_result_title(result, "de"), "Deutscher Titel")

    def test_falls_back_to_default_lang_then_name(self):
        """Test falling through to eng, then to the raw name, when unmatched."""
        result = {
            "name": "Raw Name",
            "translations": {"eng": "English Title"},
        }
        self.assertEqual(tvdb.get_search_result_title(result, "de"), "English Title")

        no_translations_result = {"name": "Raw Name", "translations": {}}
        self.assertEqual(
            tvdb.get_search_result_title(no_translations_result, "de"),
            "Raw Name",
        )


class ToTvdbLangCandidatesEnglishTests(TestCase):
    """Test TMDB_LANG="en" maps straight to TVDB's "eng"."""

    def test_english_maps_to_eng(self):
        """Test "en" yields "eng", not a 2-letter code TVDB always 404s."""
        self.assertEqual(tvdb.to_tvdb_lang_candidates("en"), ("eng",))

    @patch("app.providers.tvdb._fetch_translation")
    def test_get_translation_english_makes_a_single_request(self, mock_fetch):
        """Test TMDB_LANG="en" requests only "eng", not a doomed "en" first."""
        mock_fetch.return_value = {"name": "Origin", "overview": "Overview."}

        tvdb.get_translation("episodes", 1, "en")

        mock_fetch.assert_called_once_with("episodes", 1, "eng")


class GetTranslationCachingTests(TestCase):
    """Test get_translation's caching and cross-worker de-duplication."""

    @patch("app.providers.tvdb._fetch_translation")
    def test_missing_translation_is_cached(self, mock_fetch):
        """Test a translation missing in every language is not re-requested."""
        mock_fetch.return_value = None

        first = tvdb.get_translation("episodes", 1, "de")
        calls_after_first = mock_fetch.call_count
        second = tvdb.get_translation("episodes", 1, "de")

        self.assertEqual(first, {"name": None, "overview": None})
        self.assertEqual(second, first)
        self.assertEqual(mock_fetch.call_count, calls_after_first)

    @patch("app.providers.tvdb._fetch_translation")
    def test_concurrent_requests_fetch_a_translation_once(self, mock_fetch):
        """Test workers asking for the same uncached translation fetch it once."""
        fetch_count = 0
        count_lock = threading.Lock()

        def slow_fetch(_resource, _resource_id, _lang):
            nonlocal fetch_count
            with count_lock:
                fetch_count += 1
            time.sleep(0.2)
            return {"name": "Origin", "overview": "Overview."}

        mock_fetch.side_effect = slow_fetch

        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = [
                executor.submit(tvdb.get_translation, "episodes", 1, "eng")
                for _ in range(3)
            ]
            results = [future.result() for future in futures]

        self.assertEqual(fetch_count, 1)
        self.assertEqual(
            results,
            [{"name": "Origin", "overview": "Overview."}] * 3,
        )

    @patch("app.providers.tvdb.TRANSLATION_LOCK_WAIT", 0.2)
    @patch("app.providers.tvdb._fetch_translation")
    def test_stale_lock_falls_back_to_fetching(self, mock_fetch):
        """Test a lock left by a dead worker only delays the fetch briefly."""
        mock_fetch.return_value = {"name": "Origin", "overview": "Overview."}
        cache_key = tvdb.translation_cache_key("episodes", 1, "eng")
        cache.set(f"{cache_key}_lock", 1, 60)

        result = tvdb.get_translation("episodes", 1, "eng")

        self.assertEqual(result, {"name": "Origin", "overview": "Overview."})
        mock_fetch.assert_called_once_with("episodes", 1, "eng")

    @patch("app.providers.tvdb.TRANSLATION_LOCK_WAIT", 5)
    @patch("app.providers.tvdb._fetch_translation")
    def test_cache_only_does_not_wait_for_another_workers_lock(self, mock_fetch):
        """Test cache-only pages fail fast instead of waiting on a fetch lock."""
        mock_fetch.side_effect = services.MetadataNotCachedError(tvdb.PROVIDER, "url")
        cache_key = tvdb.translation_cache_key("episodes", 1, "eng")
        cache.set(f"{cache_key}_lock", 1, 60)

        started = time.monotonic()
        with services.cache_only(), self.assertRaises(services.MetadataNotCachedError):
            tvdb.get_translation("episodes", 1, "eng")

        self.assertLess(time.monotonic() - started, 1)


class SeriesWithSeasonsTranslationFetchTests(TestCase):
    """Test series_with_seasons fetches a season's translations efficiently."""

    EPISODE_COUNT = 12

    def setUp(self):
        """Mock the episode list and series record of a 12-episode season."""
        episodes = [
            {
                "id": 1000 + number,
                "seasonNumber": 1,
                "number": number,
                "name": f"Native {number}",
                "overview": "",
            }
            for number in range(1, self.EPISODE_COUNT + 1)
        ]
        for target, value in (
            ("app.providers.tvdb.get_series_episodes", episodes),
            ("app.providers.tvdb.series", None),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # conftest runs translations on one thread for vcrpy; nothing is recorded here.
    @patch("app.providers.tvdb.TRANSLATION_FETCH_WORKERS", 8)
    @patch("app.providers.tvdb._fetch_translation")
    def test_translations_are_fetched_concurrently(self, mock_fetch):
        """Test a cold season does not fetch one translation after another."""
        in_flight = 0
        max_in_flight = 0
        count_lock = threading.Lock()

        def slow_fetch(_resource, resource_id, _lang):
            nonlocal in_flight, max_in_flight
            with count_lock:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            time.sleep(0.1)
            with count_lock:
                in_flight -= 1
            return {"name": f"Title {resource_id}", "overview": None}

        mock_fetch.side_effect = slow_fetch

        with self.settings(TMDB_LANG="en"):
            result = tvdb.series_with_seasons(305074, [1])

        self.assertGreater(max_in_flight, 1)
        self.assertEqual(
            [episode["title"] for episode in result["season/1"]["episodes"]],
            [f"Title {1000 + n}" for n in range(1, self.EPISODE_COUNT + 1)],
        )

    @patch("app.providers.tvdb._fetch_translation")
    def test_cached_translations_are_not_refetched(self, mock_fetch):
        """Test a warm season build makes no translation requests."""
        mock_fetch.return_value = {"name": "Title", "overview": None}
        with self.settings(TMDB_LANG="en"):
            tvdb.series_with_seasons(305074, [1])
            mock_fetch.reset_mock()
            tvdb.series_with_seasons(305074, [1])

        mock_fetch.assert_not_called()

    @patch("app.providers.tvdb._fetch_translation")
    def test_translation_threads_keep_cache_only(self, mock_fetch):
        """Test cache_only() still applies inside the translation threads."""
        seen_cache_only = []

        def record_fetch(_resource, _resource_id, _lang):
            seen_cache_only.append(services.is_cache_only())
            raise services.MetadataNotCachedError(tvdb.PROVIDER, "url")

        mock_fetch.side_effect = record_fetch

        with (
            self.settings(TMDB_LANG="en"),
            services.cache_only(),
            self.assertRaises(services.MetadataNotCachedError),
        ):
            tvdb.series_with_seasons(305074, [1])

        self.assertTrue(seen_cache_only)
        self.assertTrue(all(seen_cache_only))


class GetBackdropTests(TestCase):
    """Test choosing the series background artwork as the backdrop."""

    def test_get_backdrop_picks_highest_scored_background(self):
        """Test only type-3 artworks count and the highest score wins."""
        artworks = [
            {"type": 2, "image": "poster.jpg", "score": 999},
            {"type": 3, "image": "low.jpg", "score": 10},
            {"type": 3, "image": "high.jpg", "score": 50},
        ]
        self.assertEqual(tvdb.get_backdrop(artworks), "high.jpg")

    def test_get_backdrop_treats_missing_score_as_zero(self):
        """Test a missing or None score sorts as 0 instead of raising."""
        artworks = [
            {"type": 3, "image": "a.jpg"},
            {"type": 3, "image": "b.jpg", "score": None},
            {"type": 3, "image": "c.jpg", "score": 1},
        ]
        self.assertEqual(tvdb.get_backdrop(artworks), "c.jpg")

    def test_get_backdrop_tie_keeps_first(self):
        """Test equal scores keep the first artwork."""
        artworks = [
            {"type": 3, "image": "a.jpg", "score": 5},
            {"type": 3, "image": "b.jpg", "score": 5},
        ]
        self.assertEqual(tvdb.get_backdrop(artworks), "a.jpg")

    def test_get_backdrop_empty_without_backgrounds(self):
        """Test no artworks or no type-3 artworks give an empty backdrop."""
        self.assertEqual(tvdb.get_backdrop(None), "")
        self.assertEqual(tvdb.get_backdrop([{"type": 2, "image": "p.jpg"}]), "")
