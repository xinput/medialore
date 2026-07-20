from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import (
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Sources,
    Status,
)


class AnimeEpisodeModel(TestCase):
    """Test the custom save of the AnimeEpisode model."""

    def setUp(self):
        """Create test data."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        self.series_item = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
        )
        # status=Planning on a fresh AnimeSeries with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - mock it
        # locally here so the rest of setUp/tests are unaffected.
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            self.series = AnimeSeries.objects.create(
                item=self.series_item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        self.season_item = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.season = AnimeSeason.objects.create(
            item=self.season_item,
            user=self.user,
            related_series=self.series,
            status=Status.PLANNING.value,
        )

        self.episode_item = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_first_episode_sets_season_in_progress(self, mock_get_metadata):
        """Test first episode sets season to IN_PROGRESS."""
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}, {"episode_number": 2}],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.IN_PROGRESS.value)

        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.IN_PROGRESS.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_last_episode_sets_season_completed(self, mock_get_metadata):
        """Test last episode sets season to COMPLETED."""
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)

        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.COMPLETED.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_filling_last_gap_out_of_order_completes_season(self, mock_get_metadata):
        """Test filling the last gap out of order still completes the season.

        Watching every episode except the finale, then watching an
        earlier gap last (not the finale itself), must still complete the
        season - completion depends on full coverage, not on which episode
        happened to trigger the save.
        """
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [
                    {"episode_number": 1},
                    {"episode_number": 2},
                    {"episode_number": 3},
                ],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )

        ep_item3 = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode 3",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=3,
        )
        AnimeEpisode.objects.create(
            item=ep_item3,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.IN_PROGRESS.value)

        ep_item2 = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode 2",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=2,
        )
        AnimeEpisode.objects.create(
            item=ep_item2,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.series.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)
        self.assertEqual(self.series.status, Status.COMPLETED.value)
        self.assertEqual(self.season.progress, 3)

    @patch("app.models.providers.services.get_media_metadata")
    def test_delete_episode_reverts_completed_season(self, mock_get_metadata):
        """Test deleting the finale episode reverts a completed season."""
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        episode = AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )
        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)

        episode.delete()

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.IN_PROGRESS.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_rewatch_non_finale_episode_of_completed_season_stays_completed(
        self,
        mock_get_metadata,
    ):
        """Test rewatching a non-finale episode leaves Completed alone.

        Rewatching an earlier episode of an already-fully-watched season
        must not flip it back to In Progress.
        """
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}, {"episode_number": 2}],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )

        ep_item2 = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode 2",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=2,
        )
        AnimeEpisode.objects.create(
            item=ep_item2,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.series.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)
        self.assertEqual(self.series.status, Status.COMPLETED.value)

        # Rewatch episode 1 (non-finale) - must not flip season back to In Progress.
        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now() + timedelta(days=1),
        )

        self.season.refresh_from_db()
        self.series.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)
        self.assertEqual(self.series.status, Status.COMPLETED.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_last_watched_episode_number_reflects_rewatch_not_highest_episode(
        self,
        mock_get_metadata,
    ):
        """Test last_watched_episode_number follows a rewatch, not the finale.

        progress caps at the highest known episode once Completed, so a
        rewatch of an earlier episode must be read off
        last_watched_episode_number instead - it must follow the most
        recently watched episode, not stay pinned to the finale.
        """
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [{"episode_number": 1}, {"episode_number": 2}],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now(),
        )
        ep_item2 = Item.objects.create(
            media_id="123",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Episode 2",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=2,
        )
        AnimeEpisode.objects.create(
            item=ep_item2,
            related_season=self.season,
            end_date=timezone.now(),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)
        self.assertEqual(self.season.progress, 2)
        self.assertEqual(self.season.last_watched_episode_number, 2)

        # Rewatch episode 1 - progress still reports 2 (the finale), but
        # last_watched_episode_number must now follow the rewatch.
        AnimeEpisode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=timezone.now() + timedelta(days=1),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.progress, 2)
        self.assertEqual(self.season.last_watched_episode_number, 1)
