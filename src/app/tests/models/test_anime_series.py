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


class AnimeSeriesModel(TestCase):
    """Test the @properties and custom save of the AnimeSeries model."""

    def setUp(self):
        """Create a user and a season with episodes."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        item_season1 = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {
                "title": "Test Anime",
                "image": "http://example.com/image.jpg",
                "related": {"seasons": [{"season_number": 1}]},
                "season/1": {
                    "episodes": [
                        {"episode_number": 1},
                        {"episode_number": 2},
                    ],
                },
            }
            AnimeSeason.objects.create(
                item=item_season1,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

            self.series = AnimeSeries.objects.get(user=self.user)

            item_ep1 = Item.objects.create(
                media_id="1",
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_EPISODE.value,
                title="Test Anime",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=1,
            )
            AnimeEpisode.objects.create(
                item=item_ep1,
                related_season=AnimeSeason.objects.get(item=item_season1),
                end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
            )

    @patch("app.models.providers.services.get_media_metadata")
    def test_progress_excludes_specials(self, mock_get_metadata):
        """Test progress sums non-special seasons and excludes season 0."""
        mock_get_metadata.return_value = {
            "season/0": {
                "episodes": [
                    {"episode_number": 1},
                    {"episode_number": 2},
                ],
            },
            "related": {"seasons": [{"season_number": 0}]},
        }

        specials_item = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=0,
        )
        specials_season = AnimeSeason.objects.create(
            item=specials_item,
            user=self.user,
            related_series=self.series,
            status=Status.IN_PROGRESS.value,
        )
        specials_ep_item = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
            season_number=0,
            episode_number=1,
        )
        AnimeEpisode.objects.create(
            item=specials_ep_item,
            related_season=specials_season,
            end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
        )

        self.series.refresh_from_db()
        self.assertEqual(self.series.progress, 1)

    @patch("app.models.providers.services.get_media_metadata")
    def test_completed_status_creates_all_seasons(self, mock_get_metadata):
        """Test setting status to COMPLETED creates all seasons."""
        released_episodes = [
            {
                "episode_number": episode_number,
                "air_date": datetime(2020, 1, 1, tzinfo=UTC),
                "image": "http://example.com/ep.jpg",
            }
            for episode_number in range(1, 11)
        ]
        mock_get_metadata.return_value = {
            "max_progress": 10,
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {"season_number": 2, "image": "img2.jpg"},
                ],
            },
            "season/1": {
                "image": "http://example.com/image.jpg",
                "season_number": 1,
                "episodes": released_episodes,
            },
            "season/2": {
                "image": "http://example.com/image.jpg",
                "season_number": 2,
                "episodes": released_episodes,
            },
        }

        self.series.status = Status.COMPLETED.value
        self.series.save()

        self.assertEqual(self.series.anime_seasons.count(), 2)
        self.assertEqual(
            self.series.anime_seasons.filter(status=Status.COMPLETED.value).count(),
            2,
        )
        for season in self.series.anime_seasons.all():
            self.assertTrue(season.episodes.exists())

    def test_dropped_status_marks_in_progress_seasons_dropped(self):
        """Test setting status to DROPPED marks in-progress seasons as dropped."""
        self.series.status = Status.DROPPED.value
        self.series.save()

        self.assertEqual(
            AnimeSeason.objects.get(related_series=self.series).status,
            Status.DROPPED.value,
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_in_progress_status_activates_next_season(self, mock_get_metadata):
        """Test setting status to IN_PROGRESS starts the next released season."""
        AnimeSeason.objects.filter(related_series=self.series).update(
            status=Status.COMPLETED.value,
        )
        # bypass the custom save()/tracker so the next status assignment below
        # is a genuine change that triggers _start_next_available_season()
        AnimeSeries.objects.filter(pk=self.series.pk).update(
            status=Status.COMPLETED.value,
        )
        self.series.refresh_from_db()

        mock_get_metadata.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {
                        "season_number": 2,
                        "image": "img2.jpg",
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                ],
            },
        }

        self.series.status = Status.IN_PROGRESS.value
        self.series.save()

        self.assertTrue(
            AnimeSeason.objects.filter(
                related_series=self.series,
                item__season_number=2,
                status=Status.IN_PROGRESS.value,
            ).exists(),
        )
        self.assertTrue(
            UserMessage.objects.filter(
                user=self.user,
                level=UserMessageLevel.INFO,
                message=f"{self.series} Season 2 was marked as in progress "
                "automatically.",
            ).exists(),
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_planning_status_creates_earliest_season(self, mock_get_metadata):
        """Test watchlisting a series with no seasons creates the earliest season."""
        series_item = Item.objects.create(
            media_id="999",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="New Anime",
            image="http://example.com/image.jpg",
        )
        # status defaults to Completed on creation, which also fires
        # _completed() (any field is "changed" on a model's first save) -
        # give it a harmless no-op return value before that happens.
        mock_get_metadata.return_value = {"max_progress": None}
        series = AnimeSeries.objects.create(item=series_item, user=self.user)

        mock_get_metadata.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {"season_number": 2, "image": "img2.jpg"},
                ],
            },
        }

        series.status = Status.PLANNING.value
        series.save()

        self.assertEqual(series.anime_seasons.count(), 1)
        season = series.anime_seasons.get(item__season_number=1)
        self.assertEqual(season.status, Status.PLANNING.value)

    def test_planning_status_noop_if_seasons_already_exist(self):
        """Test watchlisting a series that already has seasons creates nothing new."""
        # self.series is already IN_PROGRESS from setUp - force a real
        # transition into Planning (bypassing save()) so has_changed("status")
        # is actually True below.
        AnimeSeries.objects.filter(pk=self.series.pk).update(
            status=Status.DROPPED.value,
        )
        series = AnimeSeries.objects.get(pk=self.series.pk)

        series.status = Status.PLANNING.value
        series.save()

        self.assertEqual(series.anime_seasons.count(), 1)

    @patch("app.models.providers.services.get_media_metadata")
    def test_completing_season_creates_unreleased_next_season_as_planning(
        self,
        mock_get_metadata,
    ):
        """Test completing a season creates an announced, unreleased next season.

        The unreleased next season must not block the series from completing.
        """
        series_item = Item.objects.create(
            media_id="777",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Ongoing Anime",
            image="http://example.com/image.jpg",
        )
        # status defaults to Completed on creation, which also fires
        # _completed() (any field is "changed" on a model's first save) -
        # give it a harmless no-op return value before that happens.
        mock_get_metadata.return_value = {"max_progress": None}
        series = AnimeSeries.objects.create(item=series_item, user=self.user)

        season1_item = Item.objects.create(
            media_id="777",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Ongoing Anime",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season1 = AnimeSeason.objects.create(
            item=season1_item,
            user=self.user,
            related_series=series,
            status=Status.IN_PROGRESS.value,
        )

        def mock_metadata_side_effect(
            media_type,
            _media_id,
            _source,
            _season_numbers=None,
        ):
            if media_type == MediaTypes.ANIME_SEASON.value:
                return {
                    "episodes": [
                        {
                            "episode_number": 1,
                            "air_date": datetime(2020, 1, 1, tzinfo=UTC),
                        },
                    ],
                }
            return {
                "related": {
                    "seasons": [
                        {
                            "season_number": 1,
                            "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                        },
                        {
                            "season_number": 2,
                            "image": "img2.jpg",
                            "first_air_date": datetime(2999, 1, 1, tzinfo=UTC),
                        },
                    ],
                },
            }

        mock_get_metadata.side_effect = mock_metadata_side_effect

        season1.status = Status.COMPLETED.value
        season1.save()

        season2 = series.anime_seasons.get(item__season_number=2)
        self.assertEqual(season2.status, Status.PLANNING.value)

        series.refresh_from_db()
        self.assertEqual(series.status, Status.COMPLETED.value)
