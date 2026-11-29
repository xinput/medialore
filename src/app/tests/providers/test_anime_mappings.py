import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from app.providers import anime_mappings


class AnimeMappingsTests(TestCase):
    """Tests for AniBridge mapping resolution."""

    def test_fetch_mapping_data_downloads_mapping_data(self):
        """Test mapping data downloads from AniBridge."""
        mapping_data = anime_mappings.fetch_mapping_data()

        self.assertIn("tvdb_show:74796:s17", mapping_data)
        self.assertIn("anidb:3651:R", mapping_data)

    def test_bleach_thousand_year_blood_war_part_two(self):
        """Test Bleach S17E14 maps to Thousand-Year Blood War part two."""
        mal_id, episode_number = anime_mappings.get_mal_id_from_tvdb(
            anime_mappings.fetch_mapping_data(),
            74796,
            17,
            14,
        )

        self.assertEqual(mal_id, 53998)
        self.assertEqual(episode_number, 1)

    def test_bleach_season_one_maps_directly(self):
        """Test Bleach S01E09 maps directly to original Bleach progress."""
        mal_id, episode_number = anime_mappings.get_mal_id_from_tvdb(
            anime_mappings.fetch_mapping_data(),
            74796,
            1,
            9,
        )

        self.assertEqual(mal_id, 269)
        self.assertEqual(episode_number, 9)

    def test_bleach_season_two_maps_to_continuing_mal_progress(self):
        """Test Bleach S02E02 maps to episode 22 of original Bleach."""
        mal_id, episode_number = anime_mappings.get_mal_id_from_tvdb(
            anime_mappings.fetch_mapping_data(),
            74796,
            2,
            2,
        )

        self.assertEqual(mal_id, 269)
        self.assertEqual(episode_number, 22)

    def test_get_mal_id_from_tvdb_returns_tuple_with_episode_number_none(self):
        """Test get_mal_id_from_tvdb returns a 2-tuple even when episode_number is None."""  # noqa: E501, W505
        mapping_data = {"tvdb_show:74796:s1": {"mal:269": {}}}

        result = anime_mappings.get_mal_id_from_tvdb(mapping_data, 74796, 1, None)

        self.assertEqual(result, (269, None))

    def test_get_mal_id_from_tvdb_returns_none_tuple_on_miss_with_episode_number_none(
        self,
    ):
        """Test get_mal_id_from_tvdb returns (None, None) on a miss with episode_number None."""  # noqa: E501, W505
        result = anime_mappings.get_mal_id_from_tvdb({}, 99999, 1, None)

        self.assertEqual(result, (None, None))

    def test_get_mal_id_from_tmdb_movie_returns_tuple(self):
        """Test get_mal_id_from_tmdb_movie returns a 2-tuple, not a bare value."""
        mapping_data = {"tmdb_movie:10494": {"mal:437": {}}}

        result = anime_mappings.get_mal_id_from_tmdb_movie(mapping_data, 10494)

        self.assertEqual(result, (437, None))

    def test_get_mal_id_from_imdb_returns_tuple(self):
        """Test get_mal_id_from_imdb returns a 2-tuple, not a bare value."""
        mapping_data = {"imdb_movie:tt0156887": {"mal:437": {}}}

        result = anime_mappings.get_mal_id_from_imdb(mapping_data, "tt0156887")

        self.assertEqual(result, (437, None))


class AnimeMappingsWebhookPayloadTests(TestCase):
    """Tests webhook payloads using the real anime_mappings module."""

    def setUp(self):
        """Set up a user for webhook tests."""
        self.client = Client()
        self.credentials = {
            "username": "testuser",
            "token": "test-token",
            "plex_usernames": "testuser",
            "anime_enabled": True,
        }
        self.user = get_user_model().objects.create_superuser(**self.credentials)

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    @patch("integrations.webhooks.base.tvdb_provider.episode_by_id")
    def test_jellyfin_bleach_payload_is_detected_as_anime_via_tvdb(
        self,
        mock_tvdb_episode,
        mock_handle_anime_episode,
    ):
        """Test a Jellyfin TVDB payload for Bleach S17E14 routes via TVDB directly."""
        mock_tvdb_episode.return_value = {
            "episode_id": 999,
            "series_id": 74796,
            "season_number": 17,
            "episode_number": 14,
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Last 9 Days",
                "ProviderIds": {
                    "Tvdb": "999",
                },
                "UserData": {"Played": True},
                "SeriesName": "Bleach",
                "ParentIndexNumber": 17,
                "IndexNumber": 14,
            },
        }

        response = self.client.post(
            reverse("jellyfin_webhook", kwargs={"token": "test-token"}),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_tvdb_episode.assert_called_once_with(999)
        mock_handle_anime_episode.assert_called_once_with(
            74796,
            17,
            14,
            payload,
            self.user,
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    def test_plex_anidb_guid_payload_resolves_through_mal_hub_to_tvdb(
        self,
        mock_handle_anime_episode,
    ):
        """Test a Plex Hama AniDB GUID hops anidb->mal->tvdb to a single target."""
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "index": 1,
                "parentIndex": 1,
                "guid": "com.plexapp.agents.hama://anidb-3651/1/1?lang=en",
            },
        }

        response = self.client.post(
            reverse("plex_webhook", kwargs={"token": "test-token"}),
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        mock_handle_anime_episode.assert_called_once_with(
            79414,
            1,
            1,
            payload,
            self.user,
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_movie")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_anidb_ambiguous_classification_falls_through_without_writing(
        self,
        mock_fetch,
        mock_handle_anime,
        mock_handle_anime_episode,
    ):
        """Test an AniDB id resolving to >1 TVDB candidate falls through, writes nothing."""  # noqa: E501, W505
        mock_fetch.return_value = {
            "anidb:3651:R": {"mal:1": {}},
            "tvdb_show:1:s1": {"mal:1": {"1-10": "1-10"}},
            "tvdb_show:2:s1": {"mal:1": {"1-10": "1-10"}},
        }
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "index": 1,
                "parentIndex": 1,
                "guid": "com.plexapp.agents.hama://anidb-3651/1/1?lang=en",
            },
        }

        response = self.client.post(
            reverse("plex_webhook", kwargs={"token": "test-token"}),
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        mock_handle_anime_episode.assert_not_called()
        mock_handle_anime.assert_not_called()


class GetTvdbCandidatesForMalIdTests(TestCase):
    """Test get_tvdb_candidates_for_mal_id."""

    def test_finds_single_candidate(self):
        """Test a MAL id with exactly one matching TVDB season is found."""
        mapping_data = {"tvdb_show:74796:s1": {"mal:269": {"1-13": "1-13"}}}

        result = anime_mappings.get_tvdb_candidates_for_mal_id(mapping_data, 269)

        self.assertEqual(result, [(74796, 1, {"1-13": "1-13"})])

    def test_finds_multiple_candidates_for_one_mal_id(self):
        """Test a season's three distinct story-arc MAL ids each resolve independently."""  # noqa: E501, W505
        mapping_data = {
            "tvdb_show:74796:s17": {
                "mal:41467": {"1-13": "1-13"},
                "mal:53998": {"14-26": "1-13"},
                "mal:56784": {"27-40": "1-14"},
            },
        }

        result = anime_mappings.get_tvdb_candidates_for_mal_id(mapping_data, 53998)

        self.assertEqual(result, [(74796, 17, {"14-26": "1-13"})])

    def test_returns_empty_list_when_no_match(self):
        """Test an unmapped MAL id returns an empty list, not None."""
        mapping_data = {"tvdb_show:74796:s1": {"mal:269": {}}}

        result = anime_mappings.get_tvdb_candidates_for_mal_id(mapping_data, 99999)

        self.assertEqual(result, [])

    def test_ignores_non_tvdb_show_descriptors(self):
        """Test anidb/tmdb_movie source descriptors don't produce false candidates."""
        mapping_data = {
            "anidb:3651:R": {"mal:269": {}},
            "tmdb_movie:123": {"mal:269": {}},
        }

        result = anime_mappings.get_tvdb_candidates_for_mal_id(mapping_data, 269)

        self.assertEqual(result, [])


class MapMalProgressToTvdbTests(TestCase):
    """Test map_mal_progress_to_tvdb."""

    def test_direct_mapping_when_ranges_empty(self):
        """Test empty ranges means a direct 1:1 episode mapping."""
        result = anime_mappings.map_mal_progress_to_tvdb({}, 9)

        self.assertEqual(result, 9)

    def test_maps_progress_within_a_simple_range(self):
        """Test a progress count within one simple source/target range pair."""
        result = anime_mappings.map_mal_progress_to_tvdb({"14-26": "1-13"}, 5)

        self.assertEqual(result, 18)

    def test_returns_none_when_progress_outside_every_range(self):
        """Test a progress count outside all ranges returns None."""
        result = anime_mappings.map_mal_progress_to_tvdb({"14-26": "1-13"}, 999)

        self.assertIsNone(result)

    def test_returns_none_for_ratio_based_target_ranges(self):
        """Test ratio-compressed ranges are treated as unmappable (best-effort scope)."""  # noqa: E501, W505
        result = anime_mappings.map_mal_progress_to_tvdb({"1-13": "1-13|2"}, 5)

        self.assertIsNone(result)


class ClassifyMalMappingTests(TestCase):
    """Test classify_mal_mapping's 4-outcome contract plus progress=0 short-circuit."""

    def test_not_found_when_no_candidates_exist(self):
        """Test a MAL id with no AniBridge mapping at all."""
        result = anime_mappings.classify_mal_mapping({}, 99999, 5)

        self.assertEqual(result.outcome, anime_mappings.NOT_FOUND)
        self.assertIsNone(result.tvdb_id)

    def test_no_clean_candidate_when_progress_outside_every_range(self):
        """Test candidates exist but none round-trip the progress."""
        mapping_data = {"tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}}}

        result = anime_mappings.classify_mal_mapping(mapping_data, 53998, 999)

        self.assertEqual(result.outcome, anime_mappings.NO_CLEAN_CANDIDATE)

    def test_single_clean_candidate_returns_resolved_episode(self):
        """Test exactly one candidate round-tripping returns its resolved location."""
        mapping_data = {"tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}}}

        result = anime_mappings.classify_mal_mapping(mapping_data, 53998, 5)

        self.assertEqual(result.outcome, anime_mappings.SINGLE_CLEAN_CANDIDATE)
        self.assertEqual(result.tvdb_id, 74796)
        self.assertEqual(result.season_number, 17)
        self.assertEqual(result.episode_number, 18)

    def test_multiple_clean_candidates_when_more_than_one_round_trips(self):
        """Test two candidates both containing the same progress value are flagged."""
        mapping_data = {
            "tvdb_show:1:s1": {"mal:1": {"1-10": "1-10"}},
            "tvdb_show:2:s1": {"mal:1": {"1-10": "1-10"}},
        }

        result = anime_mappings.classify_mal_mapping(mapping_data, 1, 5)

        self.assertEqual(result.outcome, anime_mappings.MULTIPLE_CLEAN_CANDIDATES)

    def test_progress_zero_short_circuits_to_single_clean_candidate(self):
        """Test progress=0 (never started) skips the range check entirely."""
        mapping_data = {"tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}}}

        result = anime_mappings.classify_mal_mapping(mapping_data, 53998, 0)

        self.assertEqual(result.outcome, anime_mappings.SINGLE_CLEAN_CANDIDATE)
        self.assertEqual(result.tvdb_id, 74796)
        self.assertEqual(result.season_number, 17)
        self.assertEqual(result.episode_number, 0)

    def test_progress_zero_with_multiple_candidates_is_flagged(self):
        """Test progress=0 with more than one TVDB candidate is still flagged."""
        mapping_data = {
            "tvdb_show:1:s1": {"mal:1": {"1-10": "1-10"}},
            "tvdb_show:2:s1": {"mal:1": {"1-10": "1-10"}},
        }

        result = anime_mappings.classify_mal_mapping(mapping_data, 1, 0)

        self.assertEqual(result.outcome, anime_mappings.MULTIPLE_CLEAN_CANDIDATES)

    def test_progress_zero_with_no_candidates_is_not_found(self):
        """Test progress=0 with zero TVDB candidates is still not-found."""
        result = anime_mappings.classify_mal_mapping({}, 99999, 0)

        self.assertEqual(result.outcome, anime_mappings.NOT_FOUND)


class IsTvdbAnimeSeasonTests(TestCase):
    """Test is_tvdb_anime_season."""

    def test_true_when_descriptor_exists(self):
        """Test a season AniBridge tracks as anime returns True."""
        mapping_data = {"tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}}}

        result = anime_mappings.is_tvdb_anime_season(mapping_data, 74796, 17)

        self.assertTrue(result)

    def test_false_when_season_number_does_not_match(self):
        """Test the same series but a different season returns False."""
        mapping_data = {"tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}}}

        result = anime_mappings.is_tvdb_anime_season(mapping_data, 74796, 1)

        self.assertFalse(result)

    def test_false_for_empty_mapping_data(self):
        """Test an empty mapping dict returns False, not an error."""
        result = anime_mappings.is_tvdb_anime_season({}, 1, 1)

        self.assertFalse(result)


class CachedMalIdFromTvdbTests(TestCase):
    """Test cached_mal_id_from_tvdb."""

    def setUp(self):
        """Start every test without cached lookups."""
        cache.clear()

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_repeat_lookup_does_not_load_the_mapping(self, mock_fetch):
        """Test only the first lookup of a season loads the full mapping.

        The mapping is several MB; loading it from the cache on every Home
        card made anime-heavy pages take seconds.
        """
        mock_fetch.return_value = {
            "tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}},
        }

        first = anime_mappings.cached_mal_id_from_tvdb(74796, 17)
        second = anime_mappings.cached_mal_id_from_tvdb(74796, 17)

        self.assertEqual(first, 53998)
        self.assertEqual(second, 53998)
        mock_fetch.assert_called_once()

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_miss_is_cached_too(self, mock_fetch):
        """Test a season with no MAL mapping is not looked up again."""
        mock_fetch.return_value = {}

        first = anime_mappings.cached_mal_id_from_tvdb(1, 1)
        second = anime_mappings.cached_mal_id_from_tvdb(1, 1)

        self.assertIsNone(first)
        self.assertIsNone(second)
        mock_fetch.assert_called_once()
