from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
    UserMessage,
    UserMessageLevel,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class TVModel(TestCase):
    """Test the @properties and custom save of the TV model."""

    def setUp(self):
        """Create a user and a season with episodes."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        item_season1 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        season1 = Season.objects.create(
            item=item_season1,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        self.tv = TV.objects.get(user=self.user)

        item_ep1 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=item_ep1,
            related_season=season1,
            end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
        )

        item_ep2 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=2,
        )
        Episode.objects.create(
            item=item_ep2,
            related_season=season1,
            end_date=datetime(2023, 6, 2, 0, 0, tzinfo=UTC),
        )

        item_season2 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=2,
        )

        season2 = Season.objects.create(
            item=item_season2,
            related_tv=self.tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        item_ep3 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=2,
            episode_number=1,
        )
        Episode.objects.create(
            item=item_ep3,
            related_season=season2,
            end_date=datetime(2023, 6, 4, 0, 0, tzinfo=UTC),
        )

        item_ep4 = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=2,
            episode_number=2,
        )
        Episode.objects.create(
            item=item_ep4,
            related_season=season2,
            end_date=datetime(2023, 6, 5, 0, 0, tzinfo=UTC),
        )

    def test_tv_progress(self):
        """Test the progress property of the Season model."""
        self.assertEqual(self.tv.progress, 4)

    def test_tv_start_date(self):
        """Test the start_date property of the Season model."""
        self.assertEqual(
            self.tv.start_date,
            datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
        )

    def test_tv_end_date(self):
        """Test the end_date property of the Season model."""
        self.assertEqual(
            self.tv.end_date,
            datetime(2023, 6, 5, 0, 0, tzinfo=UTC),
        )

    def test_tv_save(self):
        """Test the custom save method of the TV model."""
        self.tv.status = Status.COMPLETED.value
        self.tv.save(update_fields=["status"])

        self.assertEqual(
            self.tv.seasons.filter(status=Status.COMPLETED.value).count(),
            10,
        )


class TVStatusTests(TestCase):
    """Test TV model status change behaviors."""

    def setUp(self):
        """Create test data."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        self.tv_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
            image="http://example.com/image.jpg",
        )

        # status=Planning on a fresh TV with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - mock it
        # locally here so the rest of setUp/tests are unaffected.
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            self.tv = TV.objects.create(
                item=self.tv_item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        self.season1_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        self.season1 = Season.objects.create(
            item=self.season1_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.IN_PROGRESS.value,
        )

        self.season2_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            image="http://example.com/image.jpg",
            season_number=2,
        )

        self.season2 = Season.objects.create(
            item=self.season2_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_completed_status_creates_all_seasons(self, mock_get_metadata):
        """Test setting status to COMPLETED creates all seasons."""
        released_episodes = [
            {
                "episode_number": episode_number,
                "air_date": datetime(2020, 1, 1, tzinfo=UTC),
            }
            for episode_number in range(1, 11)
        ]
        mock_metadata = {
            "max_progress": 10,
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {"season_number": 2, "image": "img2.jpg"},
                    {"season_number": 3, "image": "img3.jpg"},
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
            "season/3": {
                "image": "http://example.com/image.jpg",
                "season_number": 3,
                "episodes": released_episodes,
            },
        }
        mock_get_metadata.return_value = mock_metadata

        self.tv.status = Status.COMPLETED.value
        self.tv.save()

        self.assertEqual(self.tv.seasons.count(), 3)
        self.assertEqual(
            self.tv.seasons.filter(status=Status.COMPLETED.value).count(),
            3,
        )

        for season in self.tv.seasons.all():
            self.assertTrue(season.episodes.exists())

    @patch("app.models.providers.services.get_media_metadata")
    def test_completed_status_skips_unaired_episodes_and_future_seasons(
        self,
        mock_get_metadata,
    ):
        """Completed TV should only mark already aired content as watched."""
        mock_get_metadata.return_value = {
            "max_progress": 4,
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {"season_number": 2, "image": "img2.jpg"},
                    {"season_number": 3, "image": "img3.jpg"},
                ],
            },
            "season/1": {
                "image": "http://example.com/image.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": datetime(2020, 1, 1, tzinfo=UTC)},
                ],
            },
            "season/2": {
                "image": "http://example.com/image.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": datetime(2020, 1, 1, tzinfo=UTC)},
                    {"episode_number": 2, "air_date": datetime(2999, 1, 1, tzinfo=UTC)},
                ],
            },
            "season/3": {
                "image": "http://example.com/image.jpg",
                "season_number": 3,
                "episodes": [
                    {"episode_number": 1, "air_date": None},
                ],
            },
        }

        self.tv.status = Status.COMPLETED.value
        self.tv.save()

        season1 = self.tv.seasons.get(item__season_number=1)
        season2 = self.tv.seasons.get(item__season_number=2)
        season3 = self.tv.seasons.get(item__season_number=3)

        self.tv.refresh_from_db()
        season1.refresh_from_db()
        season2.refresh_from_db()
        season3.refresh_from_db()

        self.assertEqual(self.tv.status, Status.IN_PROGRESS.value)
        self.assertEqual(season1.status, Status.COMPLETED.value)
        self.assertEqual(season2.status, Status.IN_PROGRESS.value)
        self.assertEqual(season3.status, Status.PLANNING.value)
        self.assertEqual(season2.episodes.count(), 1)
        self.assertEqual(season2.progress, 1)
        self.assertFalse(season3.episodes.exists())
        self.assertTrue(
            UserMessage.objects.filter(
                user=self.user,
                level=UserMessageLevel.WARNING,
                message=f"{self.tv} was left in progress because unreleased "
                "episodes or seasons remain.",
            ).exists(),
        )
        self.assertTrue(
            UserMessage.objects.filter(
                user=self.user,
                level=UserMessageLevel.INFO,
                message=f"{self.tv} had 2 released episodes marked as watched "
                "automatically.",
            ).exists(),
        )

    def test_dropped_status_marks_in_progress_seasons_dropped(self):
        """Test setting status to DROPPED marks in-progress seasons as dropped."""
        season3_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            image="http://example.com/image.jpg",
            season_number=3,
        )

        Season.objects.create(
            item=season3_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.IN_PROGRESS.value,
        )

        self.tv.status = Status.DROPPED.value
        self.tv.save()

        self.assertEqual(
            self.tv.seasons.filter(status=Status.DROPPED.value).count(),
            2,  # season1 and season3
        )
        self.assertEqual(
            self.tv.seasons.filter(status=Status.PLANNING.value).count(),
            1,
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_in_progress_status_activates_next_season(self, mock_get_metadata):
        """Test setting status to IN_PROGRESS activates next available season."""
        self.season1.status = Status.COMPLETED.value
        self.season1.save()

        mock_get_metadata.return_value = {
            "related": {
                "seasons": [
                    {
                        "season_number": 1,
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                    {
                        "season_number": 2,
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                ],
            },
        }

        self.tv.status = Status.IN_PROGRESS.value
        self.tv.save()

        season2 = Season.objects.get(pk=self.season2.pk)
        self.assertEqual(season2.status, Status.IN_PROGRESS.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_in_progress_status_creates_new_season_if_needed(self, mock_get_metadata):
        """Test setting status to IN_PROGRESS creates new season if needed."""
        self.season1.status = Status.COMPLETED.value
        self.season1.save()
        self.season2.status = Status.COMPLETED.value
        self.season2.save()

        mock_metadata = {
            "related": {
                "seasons": [
                    {
                        "season_number": 1,
                        "image": "img1.jpg",
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                    {
                        "season_number": 2,
                        "image": "img2.jpg",
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                    {
                        "season_number": 3,
                        "image": "img3.jpg",
                        "first_air_date": datetime(2020, 1, 1, tzinfo=UTC),
                    },
                ],
            },
        }
        mock_get_metadata.return_value = mock_metadata

        self.tv.status = Status.IN_PROGRESS.value
        self.tv.save()

        season3 = self.tv.seasons.get(item__season_number=3)
        self.assertEqual(season3.status, Status.IN_PROGRESS.value)

    def test_in_progress_status_noop_if_already_has_in_progress_season(self):
        """Test IN_PROGRESS status change does nothing if season already in progress."""
        original_season1_status = self.season1.status

        self.tv.status = Status.IN_PROGRESS.value
        self.tv.save()

        season1 = Season.objects.get(pk=self.season1.pk)
        self.assertEqual(season1.status, original_season1_status)

    @patch("app.models.providers.services.get_media_metadata")
    def test_planning_status_creates_earliest_season(self, mock_get_metadata):
        """Test watchlisting a show with no seasons creates the earliest as Planning."""
        tv_item = Item.objects.create(
            media_id="999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="New Show",
            image="http://example.com/image.jpg",
        )
        # status defaults to Completed on creation, which also fires
        # _completed() (any field is "changed" on a model's first save) -
        # give it a harmless no-op return value before that happens.
        mock_get_metadata.return_value = {"max_progress": None}
        tv = TV.objects.create(item=tv_item, user=self.user)

        mock_get_metadata.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "img1.jpg"},
                    {"season_number": 2, "image": "img2.jpg"},
                ],
            },
        }

        tv.status = Status.PLANNING.value
        tv.save()

        self.assertEqual(tv.seasons.count(), 1)
        season = tv.seasons.get(item__season_number=1)
        self.assertEqual(season.status, Status.PLANNING.value)

    def test_planning_status_noop_if_seasons_already_exist(self):
        """Test watchlisting a show that already has seasons creates nothing new."""
        # self.tv is already Planning from setUp - force a real transition into
        # it (bypassing save()) so has_changed("status") is actually True below.
        TV.objects.filter(pk=self.tv.pk).update(status=Status.DROPPED.value)
        tv = TV.objects.get(pk=self.tv.pk)

        tv.status = Status.PLANNING.value
        tv.save()

        self.assertEqual(tv.seasons.count(), 2)

    @patch("app.models.providers.services.get_media_metadata")
    def test_completing_season_creates_unreleased_next_season_as_planning(
        self,
        mock_get_metadata,
    ):
        """Test completing a season creates an announced, unreleased next season."""
        tv_item = Item.objects.create(
            media_id="555",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Ongoing Show",
            image="http://example.com/image.jpg",
        )
        # status defaults to Completed on creation, which also fires
        # _completed() (any field is "changed" on a model's first save) -
        # give it a harmless no-op return value before that happens.
        mock_get_metadata.return_value = {"max_progress": None}
        tv = TV.objects.create(item=tv_item, user=self.user)

        season1_item = Item.objects.create(
            media_id="555",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Ongoing Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season1 = Season.objects.create(
            item=season1_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )

        def mock_metadata_side_effect(
            media_type,
            _media_id,
            _source,
            _season_numbers=None,
        ):
            if media_type == MediaTypes.SEASON.value:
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

        season2 = tv.seasons.get(item__season_number=2)
        self.assertEqual(season2.status, Status.PLANNING.value)

        tv.refresh_from_db()
        self.assertEqual(tv.status, Status.COMPLETED.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_completing_season_skips_next_season_without_metadata(
        self,
        mock_get_metadata,
    ):
        """Test an announced next season without air date or poster is not planned."""
        stubs = {
            "no air date": {"image": "img2.jpg", "first_air_date": None},
            "no poster": {
                "image": settings.IMG_NONE,
                "first_air_date": datetime(2999, 1, 1, tzinfo=UTC),
            },
        }
        for media_id, (label, stub) in enumerate(stubs.items(), start=600):
            with self.subTest(label):
                mock_get_metadata.side_effect = None
                mock_get_metadata.return_value = {"max_progress": None}
                tv = TV.objects.create(
                    item=Item.objects.create(
                        media_id=str(media_id),
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.TV.value,
                        title="Announced Show",
                        image="http://example.com/image.jpg",
                    ),
                    user=self.user,
                )
                season1 = Season.objects.create(
                    item=Item.objects.create(
                        media_id=str(media_id),
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.SEASON.value,
                        title="Announced Show",
                        image="http://example.com/image.jpg",
                        season_number=1,
                    ),
                    user=self.user,
                    related_tv=tv,
                    status=Status.IN_PROGRESS.value,
                )

                def mock_metadata_side_effect(
                    media_type,
                    _media_id,
                    _source,
                    _season_numbers=None,
                    stub=stub,
                ):
                    if media_type == MediaTypes.SEASON.value:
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
                                {"season_number": 2, **stub},
                            ],
                        },
                    }

                mock_get_metadata.side_effect = mock_metadata_side_effect

                season1.status = Status.COMPLETED.value
                season1.save()

                self.assertFalse(tv.seasons.filter(item__season_number=2).exists())
                tv.refresh_from_db()
                self.assertEqual(tv.status, Status.COMPLETED.value)
