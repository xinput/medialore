from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Sources,
    Status,
    UserMessage,
    UserMessageLevel,
)


class AnimeSeasonModel(TestCase):
    """Test the @properties and custom save of the AnimeSeason model."""

    def setUp(self):
        """Create a user and a series."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        self.series_item = Item.objects.create(
            media_id="1",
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
            media_id="1",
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

    def test_get_series_creates_parent_if_missing(self):
        """Test saving a season with no related_series auto-creates/finds the series."""
        other_season_item = Item.objects.create(
            media_id="2",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Other Anime",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {
                "title": "Other Anime",
                "image": "http://example.com/series.jpg",
                "related": {"seasons": [{"season_number": 1}]},
            }
            season = AnimeSeason(
                item=other_season_item,
                user=self.user,
                status=Status.PLANNING.value,
            )
            season.save()

        self.assertTrue(
            AnimeSeries.objects.filter(
                item__media_id="2",
                item__media_type=MediaTypes.ANIME_SERIES.value,
            ).exists(),
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_completed_status_creates_remaining_episodes(self, mock_get_metadata):
        """Test setting status to COMPLETED creates the season's remaining episodes."""
        mock_get_metadata.return_value = {
            "episodes": [
                {
                    "episode_number": i,
                    "air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    "image": "http://example.com/ep.jpg",
                }
                for i in range(1, 6)
            ],
        }

        self.season.status = Status.COMPLETED.value
        self.season.save()

        self.assertEqual(self.season.episodes.count(), 5)
        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.COMPLETED.value)
        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.COMPLETED.value)
        self.assertTrue(
            UserMessage.objects.filter(
                user=self.user,
                level=UserMessageLevel.INFO,
                message=f"{self.season} had 5 released episodes marked as watched "
                "automatically.",
            ).exists(),
        )

    def test_dropped_status_updates_series_status(self):
        """Test setting season status to DROPPED also drops the parent series."""
        self.season.status = Status.DROPPED.value
        self.season.save()

        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.DROPPED.value)

    def test_paused_status_updates_series_status(self):
        """Test setting season status to PAUSED also pauses the parent series."""
        self.season.status = Status.PAUSED.value
        self.season.save()

        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.PAUSED.value)

    def _watch_episode(self, episode_number, end_date):
        """Create (or add a repeat watch for) an episode of self.season."""
        item, _ = Item.objects.get_or_create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            season_number=1,
            episode_number=episode_number,
            defaults={"title": "Test Anime", "image": "http://example.com/image.jpg"},
        )
        episode = AnimeEpisode(item=item, related_season=self.season, end_date=end_date)
        AnimeEpisode.save_base(episode)

    def test_is_rewatching_false_when_progressing_normally(self):
        """is_rewatching is False when progress matches the highest watched episode."""
        self.season.status = Status.IN_PROGRESS.value
        AnimeSeason.save_base(self.season)
        self._watch_episode(1, datetime(2023, 6, 1, tzinfo=UTC))
        self._watch_episode(2, datetime(2023, 6, 2, tzinfo=UTC))

        self.assertEqual(self.season.progress, 2)
        self.assertFalse(self.season.is_rewatching)

    def test_is_rewatching_true_when_earlier_episode_rewatched(self):
        """is_rewatching is True once an earlier episode outpaces a later one."""
        self.season.status = Status.IN_PROGRESS.value
        AnimeSeason.save_base(self.season)
        self._watch_episode(1, datetime(2023, 6, 1, tzinfo=UTC))
        self._watch_episode(2, datetime(2023, 6, 2, tzinfo=UTC))
        self._watch_episode(1, datetime(2023, 6, 3, tzinfo=UTC))

        self.assertEqual(self.season.progress, 1)
        self.assertTrue(self.season.is_rewatching)

    @patch("app.models.providers.services.get_media_metadata")
    @patch("app.models.AnimeSeason.get_episode_item")
    def test_watch_method(self, mock_get_episode_item, mock_get_metadata):
        """Test watch() creates an episode with the given end_date."""
        item_ep1 = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        mock_get_episode_item.return_value = item_ep1
        mock_get_metadata.return_value = {
            "season/1": {
                "episodes": [
                    {
                        "episode_number": 1,
                        "air_date": datetime(2020, 1, 1, tzinfo=UTC),
                        "image": "http://example.com/ep.jpg",
                    },
                ],
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        end_date = datetime(2023, 6, 1, 0, 0, tzinfo=UTC)
        self.season.watch(1, end_date)

        episode = AnimeEpisode.objects.get(related_season=self.season)
        self.assertEqual(episode.end_date, end_date)
