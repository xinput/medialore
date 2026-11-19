import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
    UserMessage,
)
from app.providers import anime_mappings
from events.models import NowPlaying
from integrations.webhooks import now_playing as now_playing_helpers
from integrations.webhooks.jellyfin import JellyfinWebhookProcessor


class JellyfinWebhookTests(TestCase):
    """Tests for Jellyfin webhook."""

    def setUp(self):
        """Set up test data."""
        self.client = Client()
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("jellyfin_webhook", kwargs={"token": "test-token"})

    def test_invalid_token(self):
        """Test webhook with invalid token returns 401."""
        url = reverse("jellyfin_webhook", kwargs={"token": "invalid-token"})
        response = self.client.post(url, data={}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_tv_episode_mark_played(self):
        """Test webhook handles TV episode mark played event."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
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

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.tv.tvdb_provider.series_tmdb_id")
    @patch("app.providers.tmdb.find")
    @patch("integrations.webhooks.tv.tvdb_provider.episode_by_id")
    def test_tv_episode_uses_imdb_fallback_when_tvdb_missing(
        self,
        mock_tvdb_episode,
        mock_tmdb_find,
        mock_series_tmdb_id,
        mock_handle_tv_episode,
    ):
        """Test TV episodes can resolve through IMDB when TVDB is missing."""
        mock_tmdb_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 12345,
                    "season_number": 2,
                    "episode_number": 8,
                },
            ],
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode",
                "ProviderIds": {
                    "Tmdb": "",
                    "Imdb": "tt38990690",
                    "Tvdb": "",
                },
                "SeriesName": "Test Show",
                "ParentIndexNumber": 2,
                "IndexNumber": 8,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_tvdb_episode.assert_not_called()
        mock_series_tmdb_id.assert_not_called()
        mock_tmdb_find.assert_called_once_with("tt38990690", "imdb_id")
        mock_handle_tv_episode.assert_called_once_with(
            12345,
            2,
            8,
            payload,
            self.user,
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.tv.tvdb_provider.series_tmdb_id")
    @patch("app.providers.tmdb.find")
    @patch("integrations.webhooks.tv.tvdb_provider.episode_by_id")
    def test_tv_episode_uses_imdb_fallback_when_tvdb_tmdb_lookup_misses(
        self,
        mock_tvdb_episode,
        mock_tmdb_find,
        mock_series_tmdb_id,
        mock_handle_tv_episode,
    ):
        """Test IMDB is used after TVDB when TMDB cannot match the TVDB ID."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])
        mock_series_tmdb_id.return_value = None
        mock_tvdb_episode.return_value = {
            "episode_id": 999,
            "series_id": 123,
            "season_number": 2,
            "episode_number": 8,
        }
        mock_tmdb_find.side_effect = [
            {"tv_episode_results": []},
            {
                "tv_episode_results": [
                    {
                        "show_id": 12345,
                        "season_number": 2,
                        "episode_number": 8,
                    },
                ],
            },
        ]
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode",
                "ProviderIds": {
                    "Imdb": "tt38990690",
                    "Tvdb": "999",
                },
                "SeriesName": "Test Show",
                "ParentIndexNumber": 2,
                "IndexNumber": 8,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_tvdb_episode.assert_called_once_with(999)
        self.assertEqual(mock_tmdb_find.call_count, 2)
        mock_tmdb_find.assert_any_call("999", "tvdb_id")
        mock_tmdb_find.assert_any_call("tt38990690", "imdb_id")
        mock_series_tmdb_id.assert_called_once_with(123)
        mock_handle_tv_episode.assert_called_once_with(
            12345,
            2,
            8,
            payload,
            self.user,
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.tv.tvdb_provider.series_tmdb_id")
    @patch("app.providers.tmdb.find")
    @patch("integrations.webhooks.tv.tvdb_provider.episode_by_id")
    def test_tv_episode_uses_tvdb_series_tmdb_id_when_tmdb_find_misses(
        self,
        mock_tvdb_episode,
        mock_tmdb_find,
        mock_series_tmdb_id,
        mock_handle_tv_episode,
    ):
        """Test TVDB series remote IDs are used when TMDB cannot find the episode."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])
        mock_tvdb_episode.return_value = {
            "episode_id": 999,
            "series_id": 459821,
            "season_number": 1,
            "episode_number": 3,
        }
        mock_tmdb_find.return_value = {"tv_episode_results": []}
        mock_series_tmdb_id.return_value = "283657"
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode",
                "ProviderIds": {
                    "Imdb": "tt35668375",
                    "Tvdb": "999",
                },
                "SeriesName": "Glory",
                "ParentIndexNumber": 1,
                "IndexNumber": 3,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_tvdb_episode.assert_called_once_with(999)
        mock_tmdb_find.assert_called_once_with("999", "tvdb_id")
        mock_series_tmdb_id.assert_called_once_with(459821)
        mock_handle_tv_episode.assert_called_once_with(
            "283657",
            1,
            3,
            payload,
            self.user,
        )

    def test_mark_played_ignored_when_disabled(self):
        """Test Jellyfin MarkPlayed events are ignored by default."""
        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_mark_played_enabled(self):
        """Test Jellyfin MarkPlayed events are handled when enabled."""
        self.user.jellyfin_mark_played_enabled = True
        self.user.save(update_fields=["jellyfin_mark_played_enabled"])
        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(
            item__media_id="603",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    def test_mark_unplayed_enabled_deletes_movie_instance(self):
        """Test Jellyfin MarkUnplayed removes a watched movie when enabled."""
        self.user.jellyfin_mark_played_enabled = True
        self.user.jellyfin_mark_unplayed_enabled = True
        self.user.save(
            update_fields=[
                "jellyfin_mark_played_enabled",
                "jellyfin_mark_unplayed_enabled",
            ],
        )
        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        payload["Event"] = "MarkUnplayed"
        payload["Item"]["UserData"]["Played"] = False
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_mark_unplayed_enabled_deletes_tv_episode(self):
        """Test Jellyfin MarkUnplayed removes a watched episode when enabled."""
        self.user.jellyfin_mark_played_enabled = True
        self.user.jellyfin_mark_unplayed_enabled = True
        self.user.save(
            update_fields=[
                "jellyfin_mark_played_enabled",
                "jellyfin_mark_unplayed_enabled",
            ],
        )
        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "UserData": {"Played": True},
            },
        }

        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        payload["Event"] = "MarkUnplayed"
        payload["Item"]["UserData"]["Played"] = False
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Episode.objects.count(), 0)

    @patch("app.models.providers.services.get_media_metadata")
    def test_mark_unplayed_completed_episode_updates_parent_statuses(
        self,
        mock_get_metadata,
    ):
        """Test unplaying a finale moves completed parents back to in progress."""
        # status=Planning on a fresh TV with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - return no
        # seasons for this call so it doesn't pre-create the season below.
        mock_get_metadata.return_value = {"related": {"seasons": []}}
        tv_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
            image="http://example.com/image.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}],
            },
            "related": {
                "seasons": [{"season_number": 1}],
            },
        }
        season_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test Episode",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )
        season.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(tv.status, Status.COMPLETED.value)

        JellyfinWebhookProcessor()._delete_tv_episode("123", 1, 1, self.user)

        self.assertEqual(Episode.objects.count(), 0)
        season.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.models.providers.services.get_media_metadata")
    def test_rewatch_via_webhook_does_not_refire_completion_toast(
        self,
        mock_get_metadata,
        mock_tv_with_seasons,
    ):
        """Test a rewatch through the webhook doesn't refire the toast.

        Rewatching an episode of an already-Completed show through the
        webhook must not manufacture a fake Completed -> In Progress ->
        Completed cycle and refire the completion toast - the webhook
        handler must not force status to In Progress ahead of
        Episode.save()'s own (already-correct) completion check.
        """
        mock_tv_with_seasons.return_value = {
            "title": "Test Show",
            "title_en": "",
            "image": "http://example.com/image.jpg",
            "season/1": {
                "image": "http://example.com/image.jpg",
                "episodes": [{"episode_number": 1}],
            },
        }

        # status=Planning on a fresh TV with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - return
        # no seasons for this call so it doesn't pre-create the season below.
        mock_get_metadata.return_value = {"related": {"seasons": []}}
        tv_item = Item.objects.create(
            media_id="124",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
            image="http://example.com/image.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        mock_get_metadata.return_value = {
            "season/1": {"episodes": [{"episode_number": 1}]},
            "related": {"seasons": [{"season_number": 1}]},
        }
        season_item = Item.objects.create(
            media_id="124",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id="124",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test Episode",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )
        season.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(tv.status, Status.COMPLETED.value)

        UserMessage.objects.all().delete()

        payload = {
            "Event": "Stop",
            "Item": {"UserData": {"Played": True}},
        }
        JellyfinWebhookProcessor()._handle_tv_episode(
            "124",
            1,
            1,
            payload,
            self.user,
        )

        season.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertFalse(
            UserMessage.objects.filter(
                message__icontains="marked as completed automatically",
            ).exists(),
        )

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.models.providers.services.get_media_metadata")
    def test_duplicate_tv_play_within_5_seconds_is_skipped(
        self,
        mock_get_metadata,
        mock_tv_with_seasons,
    ):
        """A second "played" webhook moments later doesn't record a second play."""
        metadata = {
            "title": "Test Show",
            "title_en": "",
            "image": "http://example.com/image.jpg",
            "max_progress": 2,
            "details": {"seasons": 1},
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "http://example.com/image.jpg"},
                ],
            },
            "season/1": {
                "image": "http://example.com/image.jpg",
                "episodes": [{"episode_number": 1}, {"episode_number": 2}],
            },
        }
        mock_tv_with_seasons.return_value = metadata
        mock_get_metadata.return_value = metadata
        payload = {
            "Event": "Stop",
            "Item": {"UserData": {"Played": True}},
        }

        processor = JellyfinWebhookProcessor()
        processor._handle_tv_episode("126", 1, 1, payload, self.user)
        processor._handle_tv_episode("126", 1, 1, payload, self.user)

        self.assertEqual(
            Episode.objects.filter(
                related_season__user=self.user,
                item__media_id="126",
            ).count(),
            1,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_rewatch_via_anime_webhook_does_not_refire_completion_toast(
        self,
        mock_get_metadata,
    ):
        """Test the anime rewatch case doesn't refire the toast either.

        Same regression as the TV webhook, mirrored onto AnimeSeason:
        rewatching an anime episode of an already-Completed season must
        not manufacture a fake Completed -> In Progress -> Completed
        cycle and refire the completion toast.
        """
        # status=Planning on a fresh AnimeSeries with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - return
        # no seasons for this call so it doesn't pre-create the season below.
        mock_get_metadata.return_value = {"related": {"seasons": []}}
        series_item = Item.objects.create(
            media_id="125",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
        )
        series = AnimeSeries.objects.create(
            item=series_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        season_metadata = {
            "title": "Test Anime",
            "image": "http://example.com/image.jpg",
            "episodes": [{"episode_number": 1}],
        }

        def fake_get_metadata(media_type, *_args, **_kwargs):
            # AnimeSeason.watch() (called by the webhook below) fetches
            # episode metadata a second time via ANIME_SEASON.value,
            # without reusing the season_metadata already fetched above.
            if media_type == MediaTypes.ANIME_SEASON.value:
                return season_metadata
            return {
                "title": "Test Anime",
                "image": "http://example.com/image.jpg",
                "season/1": season_metadata,
                "related": {"seasons": [{"season_number": 1}]},
            }

        mock_get_metadata.side_effect = fake_get_metadata
        season_item = Item.objects.create(
            media_id="125",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = AnimeSeason.objects.create(
            item=season_item,
            user=self.user,
            related_series=series,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id="125",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        AnimeEpisode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )
        season.refresh_from_db()
        series.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(series.status, Status.COMPLETED.value)

        UserMessage.objects.all().delete()

        payload = {
            "Event": "Stop",
            "Item": {"UserData": {"Played": True}},
        }
        JellyfinWebhookProcessor()._handle_anime_episode(
            "125",
            1,
            1,
            payload,
            self.user,
        )

        season.refresh_from_db()
        series.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(series.status, Status.COMPLETED.value)
        self.assertFalse(
            UserMessage.objects.filter(
                message__icontains="marked as completed automatically",
            ).exists(),
        )

    def test_mark_unplayed_untracked_movie_does_not_create_item(self):
        """Test Jellyfin MarkUnplayed does not create metadata for missing media."""
        self.user.jellyfin_mark_unplayed_enabled = True
        self.user.save(update_fields=["jellyfin_mark_unplayed_enabled"])
        payload = {
            "Event": "MarkUnplayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)
        self.assertFalse(
            Item.objects.filter(
                media_id="603",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
            ).exists(),
        )

    def test_mark_unplayed_untracked_anime_does_not_create_item(self):
        """Test anime MarkUnplayed does not create metadata for missing media."""
        payload = {
            "Event": "MarkUnplayed",
            "Item": {
                "UserData": {"Played": False},
            },
        }

        JellyfinWebhookProcessor()._handle_anime_movie("10494", payload, self.user)

        self.assertEqual(Anime.objects.count(), 0)
        self.assertFalse(
            Item.objects.filter(
                media_id="10494",
                source=Sources.TMDB.value,
                media_type=MediaTypes.ANIME.value,
            ).exists(),
        )

    @patch("app.providers.tmdb.movie")
    def test_anime_movie_title_refreshes_on_second_touch(self, mock_movie):
        """Test a second webhook call updates title/title_en, doesn't freeze it.

        An earlier version of this write path used get_or_create, whose
        defaults only apply on first creation - a title fetched under an
        older TMDB_LANG (or an older translations state) would stay frozen
        forever. It must now refresh on every touch.
        """
        payload = {
            "Event": "Stop",
            "Item": {"UserData": {"Played": True}},
        }
        # A single _handle_anime_movie() call triggers more than one
        # tmdb.movie() call internally (the explicit fetch, plus another via
        # Media.save()'s process_status() -> get_media_metadata() for the
        # newly-created COMPLETED instance) - return_value (not side_effect)
        # keeps every call within one invocation consistent.
        mock_movie.return_value = {
            "title": "Ein Deutscher Titel",
            "title_en": "An English Title",
            "image": "image1.jpg",
            "max_progress": 1,
        }
        JellyfinWebhookProcessor()._handle_anime_movie("10494", payload, self.user)
        item = Item.objects.get(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
        )
        self.assertEqual(item.title, "Ein Deutscher Titel")
        self.assertEqual(item.title_en, "An English Title")

        mock_movie.return_value = {
            "title": "Ein Aktualisierter Titel",
            "title_en": "An Updated Title",
            "image": "image2.jpg",
            "max_progress": 1,
        }
        JellyfinWebhookProcessor()._handle_anime_movie("10494", payload, self.user)
        item.refresh_from_db()
        self.assertEqual(item.title, "Ein Aktualisierter Titel")
        self.assertEqual(item.title_en, "An Updated Title")

    def test_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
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
            "Event": "Stop",
            "Item": {
                "Name": "Perfect Blue",
                "ProductionYear": 1997,
                "Type": "Movie",
                "ProviderIds": {"Imdb": "tt0156887"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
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
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Journey's End",
                "ProviderIds": {
                    "Tvdb": "9350138",
                    "Imdb": "tt23861604",
                },
                "UserData": {"Played": True},
                "SeriesName": "Frieren: Beyond Journey's End",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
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

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    @patch("app.providers.tmdb.find")
    def test_anime_sequel_found_via_tmdb_goes_to_tvdb_anime_season(
        self,
        mock_tmdb_find,
        mock_handle_anime_episode,
        mock_handle_tv_episode,
    ):
        """Test a TMDB-resolved anime episode is recorded on its TVDB season.

        Jellyfin knows Cyberpunk: Edgerunners 2 as TMDB show 326788 season 1;
        Medialore tracks it as TVDB 384541 season 2, as AniBridge pairs them.
        """
        mock_tmdb_find.return_value = {
            "tv_episode_results": [
                {"show_id": 326788, "season_number": 1, "episode_number": 5},
            ],
        }
        mapping = dict(cache.get(anime_mappings.CACHE_KEY))
        mapping["tmdb_show:326788:s1"] = {"tvdb_show:384541:s2": {"1-10": "1-10"}}
        cache.set(anime_mappings.CACHE_KEY, mapping)
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 5",
                "ProviderIds": {"Imdb": "tt99999999"},
                "SeriesName": "Cyberpunk: Edgerunners 2",
                "ParentIndexNumber": 1,
                "IndexNumber": 5,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_handle_anime_episode.assert_called_once_with(
            384541,
            2,
            5,
            payload,
            self.user,
        )
        mock_handle_tv_episode.assert_not_called()

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_anime_episode")
    @patch("integrations.webhooks.tv.tvdb_provider.episode_by_id")
    def test_tvdb_episode_of_tracked_anime_series_stays_anime(
        self,
        mock_tvdb_episode,
        mock_handle_anime_episode,
        mock_handle_tv_episode,
    ):
        """Test a series the user added as anime stays anime without a mapping."""
        mock_tvdb_episode.return_value = {
            "episode_id": 777,
            "series_id": 384541,
            "season_number": 2,
            "episode_number": 5,
        }
        series_item = Item.objects.create(
            media_id="384541",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Cyberpunk: Edgerunners",
            image="http://example.com/edgerunners.jpg",
        )
        # bulk_create skips save(), which would fetch TVDB metadata.
        AnimeSeries.objects.bulk_create(
            [
                AnimeSeries(
                    item=series_item,
                    user=self.user,
                    status=Status.IN_PROGRESS.value,
                ),
            ],
        )
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 5",
                "ProviderIds": {"Tvdb": "777"},
                "SeriesName": "Cyberpunk: Edgerunners",
                "ParentIndexNumber": 2,
                "IndexNumber": 5,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        mock_handle_anime_episode.assert_called_once_with(
            384541,
            2,
            5,
            payload,
            self.user,
        )
        mock_handle_tv_episode.assert_not_called()

    def test_ignored_event_types(self):
        """Test webhook ignores irrelevant event types."""
        payload = {
            "Event": "SomeOtherEvent",
            "Item": {
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "12345"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_missing_tmdb_id(self):
        """Test webhook handles missing TMDB ID gracefully."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "ProviderIds": {},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_mark_unplayed(self):
        """Test webhook handles not finished events."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603")
        self.assertEqual(movie.progress, 0)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)

    def test_repeated_watch(self):
        """Test webhook handles repeated watches."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "ProductionYear": 1999,
                "Name": "The Matrix",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        # First watch
        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        # A real rewatch: the duplicate-play window has passed.
        cache.delete_pattern("webhook_play:*")

        # Second watch
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.filter(item__media_id="603")
        self.assertEqual(movie.count(), 2)
        self.assertEqual(movie[0].status, Status.COMPLETED.value)
        self.assertEqual(movie[1].status, Status.COMPLETED.value)

    @patch("app.providers.tmdb.movie")
    def test_paused_rewatch_stays_one_entry(self, mock_movie):
        """A movie played before keeps one entry across a pause to the next day.

        Jellyfin sends UserData.Played from the last watch on every event, so
        Play must not complete it, and a Stop with a resume position is a pause.
        """
        mock_movie.return_value = {
            "title": "Independence Day",
            "title_en": "Independence Day",
            "image": "",
            "max_progress": 1,
        }

        def send(event, position):
            payload = {
                "Event": event,
                "Item": {
                    "Name": "Independence Day",
                    "Type": "Movie",
                    "ProviderIds": {"Tmdb": "602"},
                    "UserData": {
                        "Played": True,
                        "PlaybackPositionTicks": position,
                    },
                },
            }
            response = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200)

        send("Play", 0)
        send("Stop", 36_000_000_000)
        movie = Movie.objects.get(item__media_id="602")
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertIsNotNone(movie.start_date)

        send("Play", 36_000_000_000)
        send("Stop", 0)
        movie = Movie.objects.get(item__media_id="602")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertIsNotNone(movie.start_date)
        self.assertIsNotNone(movie.end_date)

    def test_extract_external_ids(self):
        """Test extracting external IDs from provider payload."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "ProviderIds": {
                    "Tmdb": "603",
                    "Tvdb": "169",
                },
            },
        }

        expected = {
            "tmdb_id": "603",
            "imdb_id": None,
            "tvdb_id": "169",
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    def test_extract_external_ids_empty(self):
        """Test handling empty provider payload."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "ProviderIds": {},
            },
        }

        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    def test_extract_external_ids_missing(self):
        """Test handling missing ProviderIds."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
            },
        }
        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    def test_get_episode_number(self):
        """Test extracting episode number from Jellyfin payload."""
        payload = {
            "Item": {
                "IndexNumber": 7,
            },
        }

        result = JellyfinWebhookProcessor()._get_episode_number(payload)

        self.assertEqual(result, 7)


@patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
@patch(
    "app.providers.services.get_media_metadata",
    return_value={"image": "https://image.tmdb.org/poster.jpg"},
)
class JellyfinNowPlayingTests(TestCase):
    """The live "now playing" banner, fed by the Jellyfin webhooks plugin."""

    def setUp(self):
        """Set up a user and the webhook URL."""
        self.client = Client()
        credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**credentials)
        self.url = reverse("jellyfin_webhook", kwargs={"token": "test-token"})

    def _post(
        self,
        event,
        item=None,
        position=250,
        *,
        paused=False,
        series=None,
        session=None,
    ):
        payload = {
            "Event": event,
            "Item": item
            or {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "RunTimeTicks": 1000,
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
            "Session": {
                "PlayState": {"PositionTicks": position, "IsPaused": paused},
                **(session or {}),
            },
        }
        if series is not None:
            payload["Series"] = series
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

    def test_play_creates_now_playing(self, mock_metadata, _mock_process):
        """Play shows the banner with title, progress and poster."""
        self._post("Play")

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.title, "The Matrix")
        self.assertEqual(now_playing.subtitle, "")
        self.assertEqual(now_playing.media_type, MediaTypes.MOVIE.value)
        self.assertEqual(now_playing.state, NowPlaying.State.PLAYING)
        self.assertAlmostEqual(now_playing.progress, 0.25)
        self.assertEqual(now_playing.image, "https://image.tmdb.org/poster.jpg")
        mock_metadata.assert_called_once_with(
            MediaTypes.MOVIE.value,
            "603",
            Sources.TMDB.value,
        )

    def test_play_stores_device(self, _mock_metadata, _mock_process):
        """The banner names the device and client that is playing."""
        self._post(
            "Play",
            session={"DeviceName": "Living Room TV", "Client": "Jellyfin Android TV"},
        )

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.device, "Living Room TV (Jellyfin Android TV)")

    def test_play_without_device_leaves_it_empty(self, _mock_metadata, _mock_process):
        """A payload without device fields stores an empty device."""
        self._post("Play")

        self.assertEqual(NowPlaying.objects.get(user=self.user).device, "")

    def test_pause_sets_paused(self, _mock_metadata, _mock_process):
        """Pause keeps the banner and marks it paused."""
        self._post("Play")
        self._post("Pause", position=500, paused=True)

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.state, NowPlaying.State.PAUSED)
        self.assertAlmostEqual(now_playing.progress, 0.5)

    def test_resume_sets_playing(self, _mock_metadata, _mock_process):
        """Resume switches the banner back to playing."""
        self._post("Pause", paused=True)
        self._post("Resume", position=600)

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.state, NowPlaying.State.PLAYING)
        self.assertAlmostEqual(now_playing.progress, 0.6)

    def test_stop_clears_now_playing(self, _mock_metadata, _mock_process):
        """Stop removes the banner."""
        self._post("Play")
        self._post("Stop")

        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())

    def test_scrobble_clears_now_playing(self, _mock_metadata, _mock_process):
        """Scrobble (watched threshold reached) removes the banner, like Plex."""
        self._post("Play")
        self._post("Scrobble")

        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())

    def test_episode_title_subtitle_and_series_poster(
        self,
        mock_metadata,
        _mock_process,
    ):
        """An episode shows the series name, SxxEyy and the series poster."""
        self._post(
            "Play",
            item={
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 2,
                "RunTimeTicks": 2000,
                "ProviderIds": {"Tvdb": "303822"},
                "UserData": {"Played": False},
            },
            position=500,
            series={"ProviderIds": {"Tmdb": "1668"}},
        )

        now_playing = NowPlaying.objects.get(user=self.user)
        self.assertEqual(now_playing.title, "Friends")
        self.assertEqual(now_playing.subtitle, "S01E02")
        self.assertEqual(now_playing.media_type, MediaTypes.TV.value)
        self.assertAlmostEqual(now_playing.progress, 0.25)
        mock_metadata.assert_called_once_with(
            MediaTypes.TV.value,
            "1668",
            Sources.TMDB.value,
        )

    def test_missing_play_state_means_no_progress(
        self,
        _mock_metadata,
        _mock_process,
    ):
        """A payload without Session.PlayState still shows the banner at 0."""
        payload = {
            "Event": "Play",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(NowPlaying.objects.get(user=self.user).progress, 0)

    def test_pause_and_resume_do_not_track(self, _mock_metadata, mock_process):
        """Pause and Resume only drive the banner, not the watch history."""
        self._post("Pause", paused=True)
        self._post("Resume")

        mock_process.assert_not_called()


class DeviceLabelTests(TestCase):
    """device_label() joins the device name and client."""

    def test_name_and_client(self):
        """Both parts give "name (client)"."""
        self.assertEqual(
            now_playing_helpers.device_label("iPhone", "Jellyfin Mobile"),
            "iPhone (Jellyfin Mobile)",
        )

    def test_same_name_and_client(self):
        """An identical client is not repeated."""
        self.assertEqual(now_playing_helpers.device_label("Infuse", "infuse"), "Infuse")

    def test_one_part_or_none(self):
        """Either part alone is used; nothing gives an empty string."""
        self.assertEqual(now_playing_helpers.device_label(None, "Kodi"), "Kodi")
        self.assertEqual(now_playing_helpers.device_label("TV"), "TV")
        self.assertEqual(now_playing_helpers.device_label(None, None), "")

    def test_long_label_is_cut_to_field_length(self):
        """A label never exceeds the model field."""
        self.assertEqual(len(now_playing_helpers.device_label("x" * 300)), 100)


class JellyfinAbortedStartTests(TestCase):
    """A Stop soon after Play is an aborted start, not a finished watch.

    Jellyfin resets the resume position to 0 both when an item is played to
    the end and when playback stops in its first 5% (MinResumePct), and keeps
    UserData.Played from the last watch. Without the Play time, both Stops
    look like a finished watch.
    """

    RUNTIME_TICKS = 45 * 60 * 10_000_000  # 45 minutes

    def setUp(self):
        """Set up test data."""
        cache.delete_pattern("webhook_play:*")
        cache.delete_pattern("jellyfin_play_start:*")
        self.client = Client()
        credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**credentials)
        self.url = reverse("jellyfin_webhook", kwargs={"token": "test-token"})
        self.start = timezone.now()

    def _send(self, event, *, minutes, item_type="Episode", position=0):
        item = {
            "Id": "a1b2c3",
            "Name": "Pilot",
            "Type": item_type,
            "ProviderIds": {"Tvdb": "303821", "Tmdb": "602"},
            "SeriesName": "Friends",
            "ParentIndexNumber": 1,
            "IndexNumber": 1,
            "RunTimeTicks": self.RUNTIME_TICKS,
            "UserData": {"Played": True, "PlaybackPositionTicks": 0},
        }
        payload = {
            "Event": event,
            "Item": item,
            "Session": {"PlayState": {"PositionTicks": position}},
        }
        now = self.start + timezone.timedelta(minutes=minutes)
        with (
            patch("integrations.webhooks.jellyfin.timezone.now", return_value=now),
            patch(
                "integrations.webhooks.now_playing.now_playing_image",
                return_value="",
            ),
        ):
            response = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)

    def _stop_was_processed(self, mock_process, minutes_after_play, **play_kwargs):
        self._send("Play", minutes=0, **play_kwargs)
        mock_process.reset_mock()
        self._send("Stop", minutes=minutes_after_play)
        return mock_process.called

    @patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
    def test_restarts_of_watched_episode_are_not_plays(self, mock_process):
        """Three quick Play/Stop cycles of a watched episode record nothing."""
        for cycle in range(3):
            self._send("Play", minutes=cycle * 2)
            self._send("Stop", minutes=cycle * 2 + 1)

        stops = [
            call
            for call in mock_process.call_args_list
            if call.args[0]["Event"] == "Stop"
        ]
        self.assertEqual(stops, [])

    @patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
    def test_stop_after_full_watch_is_a_play(self, mock_process):
        """A Stop a whole runtime after Play is a finished watch."""
        self.assertTrue(self._stop_was_processed(mock_process, 44))

    @patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
    def test_stop_after_resumed_watch_is_a_play(self, mock_process):
        """Finishing the last 10 minutes of a resumed episode is a play."""
        resume_at = 35 * 60 * 10_000_000
        self.assertTrue(
            self._stop_was_processed(mock_process, 9, position=resume_at),
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._process_media")
    def test_stop_without_known_play_is_a_play(self, mock_process):
        """With no Play on record, a finished-looking Stop still counts."""
        self._send("Stop", minutes=1)
        self.assertTrue(mock_process.called)

    @patch("app.providers.tmdb.movie")
    def test_aborted_movie_start_is_not_completed(self, mock_movie):
        """A rewatched movie stopped after a minute is not marked completed."""
        mock_movie.return_value = {
            "title": "Independence Day",
            "title_en": "Independence Day",
            "image": "",
            "max_progress": 1,
        }
        self._send("Play", minutes=0, item_type="Movie")
        self._send("Stop", minutes=1, item_type="Movie")

        self.assertFalse(
            Movie.objects.filter(
                item__media_id="602",
                status=Status.COMPLETED.value,
            ).exists(),
        )
