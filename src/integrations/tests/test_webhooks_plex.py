import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from events.models import NowPlaying
from integrations.webhooks.plex import PlexWebhookProcessor


class PlexWebhookTests(TestCase):
    """Tests for Plex webhook."""

    def setUp(self):
        """Set up test data."""
        self.client = Client()
        self.credentials = {
            "username": "testuser",
            "token": "test-token",
            "plex_usernames": "testuser",
        }
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("plex_webhook", kwargs={"token": "test-token"})

    def test_invalid_token(self):
        """Test webhook with invalid token returns 401."""
        url = reverse("plex_webhook", kwargs={"token": "invalid-token"})
        response = self.client.post(url, data={}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_tv_episode_mark_played(self):
        """Test webhook handles TV episode mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {
                        "id": "imdb://tt0583459",
                    },
                    {
                        "id": "tmdb://85987",
                    },
                    {
                        "id": "tvdb://303821",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify objects were created
        tv_item = Item.objects.get(media_type=MediaTypes.TV.value, media_id="1668")
        self.assertEqual(tv_item.title, "Friends")

        tv = TV.objects.get(item=tv_item, user=self.user)
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)

        season = Season.objects.get(
            item__media_id="1668",
            item__season_number=1,
        )
        self.assertEqual(season.status, Status.IN_PROGRESS.value)

        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)

    def test_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [
                    {
                        "id": "imdb://tt0133093",
                    },
                    {
                        "id": "tmdb://603",
                    },
                    {
                        "id": "tvdb://169",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created and marked as completed
        movie = Movie.objects.get(
            item__media_id="603",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    def test_anime_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "Perfect Blue",
                "Guid": [
                    {
                        "id": "imdb://tt0156887",
                    },
                    {
                        "id": "tmdb://10494",
                    },
                    {
                        "id": "tvdb://3807",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created (TMDB-sourced) and marked as completed
        movie = Anime.objects.get(
            item__media_id="10494",
            item__source=Sources.TMDB.value,
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    def test_anime_episode_mark_played(self):
        """Test webhook handles anime episode mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {
                        "id": "imdb://tt23861604",
                    },
                    {
                        "id": "tmdb://3946240",
                    },
                    {
                        "id": "tvdb://9350138",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify the TVDB-native AnimeSeason/AnimeEpisode were created,
        # not the legacy flat MAL-backed Anime model
        self.assertEqual(Anime.objects.count(), 0)
        season = AnimeSeason.objects.get(
            item__media_id="424536",
            item__season_number=1,
            user=self.user,
        )
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        episode = AnimeEpisode.objects.get(
            related_season=season,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)

    def test_ignored_event_types(self):
        """Test webhook ignores irrelevant event types."""
        payload = {
            "event": "media.something_else",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "Movie",
                "Guid": [
                    {
                        "id": "imdb://tt12345",
                    },
                    {
                        "id": "tmdb://12345",
                    },
                    {
                        "id": "tvdb://12345",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_missing_tmdb_id(self):
        """Test webhook handles missing TMDB ID gracefully."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [],
            },
        }
        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_repeated_watch(self):
        """Test webhook handles repeated watches."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [
                    {
                        "id": "imdb://tt0133093",
                    },
                    {
                        "id": "tmdb://603",
                    },
                    {
                        "id": "tvdb://169",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        # First watch
        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        # A real rewatch: the duplicate-play window has passed.
        cache.delete_pattern("webhook_play:*")

        # Second watch
        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.filter(item__media_id="603")
        self.assertEqual(movie.count(), 2)
        self.assertEqual(movie[0].status, Status.COMPLETED.value)
        self.assertEqual(movie[1].status, Status.COMPLETED.value)

    def test_username_matching(self):
        """Test Plex username matching functionality."""
        test_cases = [
            # stored, incoming, should_match
            ("testuser", "testuser", True),  # Exact match
            ("testuser", "TestUser", True),  # Case insensitive
            ("testuser", " testuser ", True),  # Whitespace handling
            ("testuser", "testuser2", False),  # Different username
            ("testuser1,testuser2", "testuser1", True),  # First in list
            ("testuser1, testuser2", "testuser1", True),  # comma and space
            ("testuser1,testuser2", "testuser3", False),  # Not in list
        ]

        base_payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "movie",
                "title": "Test Movie",
                "Guid": [{"id": "tmdb://123"}],
            },
        }

        for i, (stored_usernames, incoming_username, should_match) in enumerate(
            test_cases,
        ):
            with self.subTest(
                f"Case {i + 1}: {stored_usernames} vs {incoming_username}",
            ):
                self.user.plex_usernames = stored_usernames
                self.user.save()
                payload = base_payload.copy()
                payload["Account"] = {"title": incoming_username}

                response = self.client.post(
                    self.url,
                    data={"payload": json.dumps(payload)},
                    format="multipart",
                )

                if should_match:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(Movie.objects.count(), 1)
                    Movie.objects.all().delete()  # Clean up for next test
                    cache.delete_pattern("webhook_play:*")
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(Movie.objects.count(), 0)

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    def test_anime_episode_anidb_guid_mark_played(self, mock_handle_anime_episode):
        """Test webhook handles anime episode with anidb guid."""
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

        data = {"payload": json.dumps(payload)}

        response = self.client.post(
            self.url,
            data=data,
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

    def test_extract_external_ids(self):
        """Test extraction of external IDs from Plex webhook payload."""
        # Setup test payload
        payload = {
            "Metadata": {
                "Guid": [
                    {"id": "tmdb://12345"},
                    {"id": "imdb://tt67890"},
                    {"id": "tvdb://98765"},
                ],
            },
        }

        # Execute
        result = PlexWebhookProcessor()._extract_external_ids(payload)

        # Assert
        expected = {
            "tmdb_id": "12345",
            "imdb_id": "tt67890",
            "tvdb_id": "98765",
            "anidb_id": None,
        }

        self.assertEqual(result, expected)

    def test_extract_external_ids_from_guid_string(self):
        """Test extraction of external IDs from Plex webhook payload."""
        # Setup test payload
        payload = {
            "Metadata": {
                "guid": "com.plexapp.agents.hama://anidb-12345/1/1?lang=en",
            },
        }

        # Execute
        result = PlexWebhookProcessor()._extract_external_ids(payload)

        # Assert
        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
            "anidb_id": "12345",
        }

        self.assertEqual(result, expected)

    def test_extract_external_ids_missing_data(self):
        """Test handling of missing or empty data."""
        payload = {"Metadata": {"Guid": []}}

        result = PlexWebhookProcessor()._extract_external_ids(payload)

        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
            "anidb_id": None,
        }
        self.assertEqual(result, expected)

    def test_get_episode_number(self):
        """Test extracting episode number from Plex payload."""
        payload = {
            "Metadata": {
                "index": 7,
            },
        }

        result = PlexWebhookProcessor()._get_episode_number(payload)

        self.assertEqual(result, 7)

    def test_play_creates_now_playing(self):
        """Test media.play creates a NowPlaying row with playing state."""
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "viewOffset": 2040000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.title, "The Matrix")
        self.assertEqual(now_playing.state, NowPlaying.State.PLAYING)
        self.assertAlmostEqual(now_playing.progress, 0.25)

    @patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
    @patch(
        "app.providers.services.get_media_metadata",
        return_value={"image": "https://image.tmdb.org/poster.jpg"},
    )
    def test_play_stores_player_title_as_device(self, _mock_metadata, _mock_process):
        """The banner names the Plex player that is playing."""
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Player": {"title": "Plex Web (Chrome)", "uuid": "abc"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            NowPlaying.objects.get(user=self.user).device,
            "Plex Web (Chrome)",
        )

    def test_pause_updates_now_playing_state(self):
        """Test media.pause sets state to paused without deleting the row."""
        play_payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "viewOffset": 2040000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        self.client.post(
            self.url,
            data={"payload": json.dumps(play_payload)},
            format="multipart",
        )

        pause_payload = dict(play_payload, event="media.pause")
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(pause_payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.state, NowPlaying.State.PAUSED)

    def test_resume_sets_state_back_to_playing(self):
        """Test media.resume sets state back to playing."""
        base_payload = {
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "viewOffset": 2040000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.play"))},
            format="multipart",
        )
        self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.pause"))},
            format="multipart",
        )
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.resume"))},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.state, NowPlaying.State.PLAYING)

    def test_stop_deletes_now_playing(self):
        """Test media.stop removes the NowPlaying row."""
        base_payload = {
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "viewOffset": 2040000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.play"))},
            format="multipart",
        )
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.stop"))},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())

    def test_scrobble_deletes_now_playing(self):
        """Test media.scrobble removes the NowPlaying row (finished watching)."""
        base_payload = {
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "viewOffset": 8000000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.play"))},
            format="multipart",
        )
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(dict(base_payload, event="media.scrobble"))},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())

    def test_tv_now_playing_has_episode_subtitle(self):
        """Test TV episode now-playing includes SxxExx subtitle."""
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "parentIndex": 1,
                "index": 1,
                "duration": 1320000,
                "viewOffset": 0,
                "Guid": [{"id": "tvdb://303821"}],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.title, "Friends")
        self.assertEqual(now_playing.subtitle, "S01E01")

    def test_play_without_view_offset_does_not_crash(self):
        """Test media.play with no viewOffset (e.g. fresh start) doesn't 500."""
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "duration": 8160000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.progress, 0)

    def test_unsupported_event_does_not_create_now_playing(self):
        """Test events outside the now-playing set are ignored entirely."""
        payload = {
            "event": "media.something_else",
            "Metadata": {
                "type": "movie",
                "title": "Movie",
                "Guid": [{"id": "tmdb://12345"}],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(NowPlaying.objects.exists())


class AnimeEpisodeWebhookMixinTests(TestCase):
    """Tests for AnimeEpisodeWebhookMixin, calling its methods directly."""

    def setUp(self):
        """Create a user and a processor instance."""
        self.user = get_user_model().objects.create_user(
            username="anime-episode-tester",
            password="12345",  # noqa: S106
        )
        self.processor = PlexWebhookProcessor()

    @staticmethod
    def _get_media_metadata_side_effect(
        media_type,
        media_id,
        source,  # noqa: ARG004
        season_numbers=None,
        episode_number=None,  # noqa: ARG004
    ):
        """Fake get_media_metadata covering exactly what _handle_anime_episode needs."""
        if media_type == MediaTypes.ANIME_SERIES.value:
            return {
                "title": f"Series {media_id}",
                "image": "http://example.com/series.jpg",
            }
        season_number = season_numbers[0]
        season_metadata = {
            "title": f"Series {media_id} Season {season_number}",
            "image": "http://example.com/season.jpg",
            "episodes": [
                {
                    "episode_number": n,
                    "title": f"Episode {n}",
                    "image": "http://example.com/ep.jpg",
                }
                for n in range(1, 30)
            ],
        }
        # get_media_metadata("animeseason", ...) unwraps the season dict itself
        # (see app.providers.services.get_media_metadata), unlike
        # "anime_series_with_seasons" which returns it keyed by "season/{N}".
        if media_type == MediaTypes.ANIME_SEASON.value:
            return season_metadata
        return {f"season/{season_number}": season_metadata}

    @patch("app.providers.services.get_media_metadata")
    def test_played_event_creates_season_and_episode(self, mock_get_metadata):
        """Test a scrobble event creates the AnimeSeason and AnimeEpisode."""
        mock_get_metadata.side_effect = self._get_media_metadata_side_effect
        payload = {"event": "media.scrobble"}

        self.processor._handle_anime_episode(424536, 1, 1, payload, self.user)

        season = AnimeSeason.objects.get(
            item__media_id="424536",
            item__season_number=1,
            user=self.user,
        )
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        episode = AnimeEpisode.objects.get(
            related_season=season,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)

    @patch("app.providers.services.get_media_metadata")
    def test_play_event_without_scrobble_creates_nothing(self, mock_get_metadata):
        """Test a media.play event (not yet finished) writes nothing."""
        payload = {"event": "media.play"}

        self.processor._handle_anime_episode(424536, 1, 1, payload, self.user)

        self.assertEqual(AnimeSeason.objects.count(), 0)
        mock_get_metadata.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    def test_duplicate_scrobble_within_5_seconds_is_skipped(self, mock_get_metadata):
        """Test a second scrobble fired moments later doesn't duplicate the episode."""
        mock_get_metadata.side_effect = self._get_media_metadata_side_effect
        payload = {"event": "media.scrobble"}

        self.processor._handle_anime_episode(424536, 1, 1, payload, self.user)
        self.processor._handle_anime_episode(424536, 1, 1, payload, self.user)

        season = AnimeSeason.objects.get(item__media_id="424536", user=self.user)
        self.assertEqual(
            AnimeEpisode.objects.filter(related_season=season).count(),
            1,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_unplayed_event_deletes_the_episode(self, mock_get_metadata):
        """Test an unplayed event removes the previously tracked episode."""
        mock_get_metadata.side_effect = self._get_media_metadata_side_effect
        self.processor._handle_anime_episode(
            424536,
            1,
            1,
            {"event": "media.scrobble"},
            self.user,
        )

        with patch.object(PlexWebhookProcessor, "_is_unplayed", return_value=True):
            self.processor._handle_anime_episode(
                424536,
                1,
                1,
                {"event": "media.scrobble"},
                self.user,
            )

        season = AnimeSeason.objects.get(item__media_id="424536", user=self.user)
        self.assertEqual(AnimeEpisode.objects.filter(related_season=season).count(), 0)

    def test_unplayed_event_with_no_existing_season_does_nothing(self):
        """Test an unplayed event for an untracked season is a no-op, not an error."""
        with patch.object(PlexWebhookProcessor, "_is_unplayed", return_value=True):
            self.processor._handle_anime_episode(
                424536,
                1,
                1,
                {"event": "media.scrobble"},
                self.user,
            )

        self.assertEqual(AnimeSeason.objects.count(), 0)
