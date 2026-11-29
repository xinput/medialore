import threading
from unittest.mock import patch

from django.test import TestCase

from app.providers import anime_metadata, services


class AnimeMetadataSeriesTests(TestCase):
    """Test anime_metadata.series()."""

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_merges_mal_data_per_season_on_mapping_hit(
        self,
        mock_tvdb_series,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test each season gets MAL score/source/broadcast when a mapping exists."""
        mock_tvdb_series.return_value = {
            "media_id": 305074,
            "title": "My Hero Academia",
            "related": {
                "seasons": [
                    {"season_number": 1, "title": "My Hero Academia"},
                    {"season_number": 2, "title": "My Hero Academia"},
                ],
            },
        }
        mock_fetch_mapping_data.return_value = {"fake": "mapping-data"}
        mal_ids_by_season = {1: 31964, 2: 33486}
        mal_data_by_id = {
            31964: {
                "score": 7.9,
                "score_count": 100,
                "details": {"source": "Manga", "broadcast": "Saturdays 17:30"},
            },
            33486: {
                "score": 7.8,
                "score_count": 90,
                "details": {"source": "Manga", "broadcast": "Saturdays 17:30"},
            },
        }
        mock_get_mal_id.side_effect = lambda _mapping, _tvdb_id, season_number, _ep: (
            mal_ids_by_season[season_number],
            None,
        )
        mock_mal_anime.side_effect = lambda mal_id: mal_data_by_id[mal_id]

        result = anime_metadata.series(305074)

        season1, season2 = result["related"]["seasons"]
        self.assertEqual(season1["score"], 7.9)
        self.assertEqual(season1["score_count"], 100)
        self.assertEqual(season1["details"]["source"], "Manga")
        self.assertEqual(season1["details"]["broadcast"], "Saturdays 17:30")
        self.assertEqual(season2["score"], 7.8)
        mock_get_mal_id.assert_any_call({"fake": "mapping-data"}, 305074, 1, None)
        mock_get_mal_id.assert_any_call({"fake": "mapping-data"}, 305074, 2, None)

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_omits_mal_fields_on_mapping_miss(
        self,
        mock_tvdb_series,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test a season with no AniBridge mapping keeps its TVDB-only fields."""
        mock_tvdb_series.return_value = {
            "media_id": 1,
            "title": "Some Anime",
            "related": {"seasons": [{"season_number": 1, "title": "Some Anime"}]},
        }
        mock_fetch_mapping_data.return_value = {}
        mock_get_mal_id.return_value = (None, None)

        result = anime_metadata.series(1)

        season1 = result["related"]["seasons"][0]
        self.assertNotIn("score", season1)
        self.assertNotIn("details", season1)
        mock_mal_anime.assert_not_called()

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_omits_mal_fields_when_mal_anime_raises(
        self,
        mock_tvdb_series,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test a stale AniBridge mapping (MAL entry gone) doesn't break the whole lookup."""  # noqa: E501, W505
        from app.providers import services  # noqa: PLC0415

        mock_tvdb_series.return_value = {
            "media_id": 1,
            "title": "Some Anime",
            "related": {"seasons": [{"season_number": 1, "title": "Some Anime"}]},
        }
        mock_fetch_mapping_data.return_value = {"fake": "mapping-data"}
        mock_get_mal_id.return_value = (999999, None)
        mock_mal_anime.side_effect = services.ProviderAPIError("mal", Exception())

        result = anime_metadata.series(1)

        season1 = result["related"]["seasons"][0]
        self.assertNotIn("score", season1)

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_adds_recommendations_from_earliest_mapped_season(
        self,
        mock_tvdb_series,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test series() sources recommendations from the earliest mapped season."""
        mock_tvdb_series.return_value = {
            "media_id": 305074,
            "title": "My Hero Academia",
            "related": {
                "seasons": [
                    {"season_number": 1, "title": "My Hero Academia"},
                    {"season_number": 2, "title": "My Hero Academia"},
                ],
            },
        }
        mock_fetch_mapping_data.return_value = {"fake": "mapping-data"}
        mal_ids_by_season = {1: 31964, 2: 33486}
        mock_get_mal_id.side_effect = lambda _mapping, _tvdb_id, season_number, _ep: (
            mal_ids_by_season[season_number],
            None,
        )
        recommendations = [
            {
                "media_id": 269,
                "source": "mal",
                "title": "Bleach",
                "media_type": "anime",
                "image": "http://example.com/bleach.jpg",
            },
        ]
        mock_mal_anime.return_value = {
            "score": 7.9,
            "score_count": 100,
            "details": {"source": "Manga", "broadcast": "Saturdays 17:30"},
            "related": {"recommendations": recommendations},
        }

        result = anime_metadata.series(305074)

        self.assertEqual(result["related"]["recommendations"], recommendations)
        mock_mal_anime.assert_called_with(31964)

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_omits_recommendations_when_no_season_is_mapped(
        self,
        mock_tvdb_series,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test series() has no recommendations key when no season maps to MAL."""
        mock_tvdb_series.return_value = {
            "media_id": 1,
            "title": "Some Anime",
            "related": {"seasons": [{"season_number": 1, "title": "Some Anime"}]},
        }
        mock_fetch_mapping_data.return_value = {}
        mock_get_mal_id.return_value = (None, None)

        result = anime_metadata.series(1)

        self.assertNotIn("recommendations", result["related"])
        mock_mal_anime.assert_not_called()


class AnimeMetadataSeriesWithSeasonsTests(TestCase):
    """Test anime_metadata.series_with_seasons()."""

    @patch("app.providers.anime_metadata.mal.anime")
    @patch("app.providers.anime_metadata.anime_mappings.get_mal_id_from_tvdb")
    @patch("app.providers.anime_metadata.anime_mappings.fetch_mapping_data")
    @patch("app.providers.anime_metadata.tvdb.series_with_seasons")
    def test_series_with_seasons_merges_mal_data(
        self,
        mock_tvdb_swseasons,
        mock_fetch_mapping_data,
        mock_get_mal_id,
        mock_mal_anime,
    ):
        """Test each requested season's entry gets MAL score/source/broadcast merged."""
        mock_tvdb_swseasons.return_value = {
            "season/1": {
                "title": "My Hero Academia",
                "season_number": 1,
                "max_progress": 13,
                "episodes": [{"episode_number": 1, "title": "Origin"}],
            },
        }
        mock_fetch_mapping_data.return_value = {"fake": "mapping-data"}
        mock_get_mal_id.return_value = (31964, None)
        mock_mal_anime.return_value = {
            "score": 7.9,
            "score_count": 100,
            "details": {"source": "Manga", "broadcast": "Saturdays 17:30"},
        }

        result = anime_metadata.series_with_seasons(305074, [1])

        season1 = result["season/1"]
        self.assertEqual(season1["score"], 7.9)
        self.assertEqual(season1["details"]["source"], "Manga")
        expected_episodes = [{"episode_number": 1, "title": "Origin"}]
        self.assertEqual(season1["episodes"], expected_episodes)

    def test_series_with_seasons_returns_empty_for_no_seasons_requested(self):
        """Test series_with_seasons short-circuits for an empty season list."""
        target = "app.providers.anime_metadata.tvdb.series_with_seasons"
        with patch(target) as mock_tvdb:
            mock_tvdb.return_value = {}
            result = anime_metadata.series_with_seasons(305074, [])
        self.assertEqual(result, {})


class AnimeMetadataEpisodeTests(TestCase):
    """Test anime_metadata.episode()."""

    @patch("app.providers.anime_metadata.tvdb.episode")
    def test_episode_delegates_to_tvdb(self, mock_tvdb_episode):
        """Test episode() delegates directly to tvdb.episode() with no MAL merge."""
        mock_tvdb_episode.return_value = {
            "title": "My Hero Academia",
            "episode_title": "Origin",
            "image": "http://example.com/ep1.jpg",
        }

        result = anime_metadata.episode(305074, 1, 1)

        self.assertEqual(result, mock_tvdb_episode.return_value)
        mock_tvdb_episode.assert_called_once_with(305074, 1, 1)


class MergeMalDataRealLookupTests(TestCase):
    """Test _merge_mal_data's real (unmocked) get_mal_id_from_tvdb call doesn't crash."""  # noqa: E501, W505

    @patch("app.providers.anime_metadata.mal.anime")
    def test_real_lookup_does_not_crash_on_mapping_hit(self, mock_mal_anime):
        """Test a real mapping hit merges MAL data without crashing."""
        mapping_data = {"tvdb_show:74796:s1": {"mal:269": {}}}
        mock_mal_anime.return_value = {
            "score": 8.0,
            "score_count": 50,
            "details": {"source": "Manga", "broadcast": "Saturdays"},
        }
        season = {"season_number": 1, "title": "Bleach"}

        with patch(
            "app.providers.anime_mappings.fetch_mapping_data",
            return_value=mapping_data,
        ):
            result = anime_metadata._merge_mal_data(season, 74796)

        self.assertEqual(result["score"], 8.0)
        mock_mal_anime.assert_called_once_with(269)

    @patch("app.providers.anime_metadata.mal.anime")
    def test_real_lookup_does_not_crash_on_mapping_miss(self, mock_mal_anime):
        """Test a real mapping miss leaves the season untouched without crashing."""
        season = {"season_number": 1, "title": "Some Anime"}

        with patch(
            "app.providers.anime_mappings.fetch_mapping_data",
            return_value={},
        ):
            result = anime_metadata._merge_mal_data(season, 99999)

        self.assertNotIn("score", result)
        mock_mal_anime.assert_not_called()


@patch(
    "app.providers.anime_metadata.anime_mappings.cached_mal_id_from_tvdb",
    lambda *_args: 31964,
)
class MalMergeCacheOnlyTests(TestCase):
    """Test the MAL merge threads keep the caller's cache_only() setting."""

    def setUp(self):
        """Record cache_only() as seen by MAL lookups in worker threads."""
        self.seen_in_threads = []

        def record_mal_anime(_mal_id):
            if threading.current_thread() is not threading.main_thread():
                self.seen_in_threads.append(services.is_cache_only())
            provider, url = "MAL", "url"
            raise services.MetadataNotCachedError(provider, url)

        patcher = patch(
            "app.providers.anime_metadata.mal.anime",
            side_effect=record_mal_anime,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("app.providers.anime_metadata.tvdb.series")
    def test_series_threads_keep_cache_only(self, mock_tvdb_series):
        """Test series() does not make live MAL requests on a cache-only page."""
        mock_tvdb_series.return_value = {
            "related": {"seasons": [{"season_number": 1}, {"season_number": 2}]},
        }

        with services.cache_only():
            anime_metadata.series(305074)

        self.assertEqual(self.seen_in_threads, [True, True])

    @patch("app.providers.anime_metadata.tvdb.series_with_seasons")
    def test_series_with_seasons_threads_keep_cache_only(self, mock_tvdb_sws):
        """Test series_with_seasons() keeps cache_only() for its MAL lookups."""
        mock_tvdb_sws.return_value = {"season/1": {"season_number": 1}}

        with services.cache_only():
            anime_metadata.series_with_seasons(305074, [1])

        self.assertEqual(self.seen_in_threads, [True])
