import datetime as dt
from unittest.mock import patch

from django.test import TestCase

from app.models import AnimeSeason, AnimeSeries, Item, MediaTypes, Status
from app.providers import services
from events.calendar.anime_series import (
    process_anime_season_episodes,
    process_anime_series,
)
from events.calendar.helpers import date_parser
from events.models import Event
from events.tests.calendar.utils import CalendarFixturesMixin


class CalendarAnimeSeriesTests(CalendarFixturesMixin, TestCase):
    """Test anime series calendar processing."""

    @patch("events.calendar.anime_series.tvdb.series")
    @patch("events.calendar.anime_series.tvdb.series_with_seasons")
    @patch("events.calendar.anime_series.get_tvmaze_episode_map")
    def test_process_anime_series(
        self,
        mock_get_tvmaze_episode_map,
        mock_series_with_seasons,
        mock_series,
    ):
        """Test processing for an anime series creates events for every season."""
        mock_series.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1},
                    {"season_number": 2},
                ],
            },
        }
        mock_series_with_seasons.return_value = {
            "season/1": {
                "image": "http://example.com/season1.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": "2026-01-20"},
                    {"episode_number": 2, "air_date": "2026-01-27"},
                ],
            },
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2026-04-20"},
                ],
            },
        }
        mock_get_tvmaze_episode_map.return_value = {
            "1_1": "2026-01-20T22:00:00+00:00",
        }

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        self.assertEqual(len(events_bulk), 3)

        season_one_item = Item.objects.get(
            media_id=self.anime_series_item.media_id,
            source=self.anime_series_item.source,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
        )
        self.assertEqual(events_bulk[0].item, season_one_item)
        self.assertEqual(events_bulk[0].content_number, 1)

        expected_date = dt.datetime.fromisoformat("2026-01-20T22:00:00+00:00")
        self.assertEqual(events_bulk[0].datetime, expected_date)

        mock_get_tvmaze_episode_map.assert_called_once_with(
            self.anime_series_item.media_id,
        )

    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_returns_when_no_seasons(self, mock_series):
        """An anime series without seasons should not be processed further."""
        mock_series.return_value = {"related": {"seasons": []}}

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_returns_when_no_data(self, mock_series):
        """A missing TVDB response should be tolerated."""
        mock_series.return_value = None

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.anime_series.tvdb.series_with_seasons")
    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_skips_seasons_missing_from_response(
        self,
        mock_series,
        mock_series_with_seasons,
    ):
        """Seasons absent from the per-season response should be skipped."""
        mock_series.return_value = {
            "related": {"seasons": [{"season_number": 1}]},
        }
        mock_series_with_seasons.return_value = {}

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        self.assertEqual(events_bulk, [])

    def test_process_anime_season_episodes_handles_no_episodes(self):
        """A season without episodes should not add events."""
        events_bulk = []
        process_anime_season_episodes(
            self.anime_series_item,
            {"season_number": 1, "episodes": []},
            events_bulk,
            tvmaze_map={},
        )

        self.assertEqual(events_bulk, [])

    def test_process_anime_season_episodes_falls_back_to_tvdb_air_date(self):
        """Episodes unmatched by TVMaze should use the TVDB air date."""
        events_bulk = []
        process_anime_season_episodes(
            self.anime_series_item,
            {
                "season_number": 3,
                "image": "http://example.com/season3.jpg",
                "episodes": [
                    {"episode_number": 1, "air_date": "2026-07-01"},
                ],
            },
            events_bulk,
            tvmaze_map={},
        )

        self.assertEqual(len(events_bulk), 1)
        self.assertEqual(events_bulk[0].content_number, 1)
        self.assertEqual(events_bulk[0].datetime, date_parser("2026-07-01"))

    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_tolerates_provider_errors(self, mock_series):
        """Provider errors while fetching series data should not raise."""
        mock_series.side_effect = services.ProviderAPIError("TVDB", "boom")

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.anime_series.get_tvmaze_episode_map")
    @patch("events.calendar.anime_series.tvdb.series_with_seasons")
    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_reopens_completed_series_with_new_season(
        self,
        mock_series,
        mock_series_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Completed anime should reopen with the discovered season as planning."""
        anime_series = AnimeSeries.objects.get(
            item=self.anime_series_item,
            user=self.user,
        )

        season_one_item = Item.objects.create(
            media_id=self.anime_series_item.media_id,
            source=self.anime_series_item.source,
            media_type=MediaTypes.ANIME_SEASON.value,
            title=self.anime_series_item.title,
            season_number=1,
        )
        AnimeSeason.objects.create(
            item=season_one_item,
            related_series=anime_series,
            user=self.user,
            status=Status.PLANNING.value,
        )
        # .update() bypasses save(), which would otherwise fire a real
        # get_media_metadata call for the COMPLETED-status branch.
        AnimeSeries.objects.filter(id=anime_series.id).update(
            status=Status.COMPLETED.value,
        )
        AnimeSeason.objects.filter(item=season_one_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Event.objects.create(
            item=season_one_item,
            content_number=1,
            datetime=date_parser("2025-01-20"),
        )

        mock_series.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1},
                    {"season_number": 2},
                ],
            },
        }
        mock_series_with_seasons.return_value = {
            "season/1": {
                "image": "http://example.com/season1.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": "2025-01-20"},
                ],
            },
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2027-01-20"},
                ],
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        season_two_item = Item.objects.get(
            media_id=self.anime_series_item.media_id,
            source=self.anime_series_item.source,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=2,
        )
        season_two = AnimeSeason.objects.get(item=season_two_item, user=self.user)
        anime_series.refresh_from_db()

        self.assertEqual(anime_series.status, Status.COMPLETED.value)
        self.assertEqual(season_two.status, Status.PLANNING.value)

    @patch("events.calendar.anime_series.get_tvmaze_episode_map")
    @patch("events.calendar.anime_series.tvdb.series_with_seasons")
    @patch("events.calendar.anime_series.tvdb.series")
    def test_process_anime_series_does_not_reopen_for_past_only_season(
        self,
        mock_series,
        mock_series_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Past-only seasons should not reopen a completed anime entry."""
        anime_series = AnimeSeries.objects.get(
            item=self.anime_series_item,
            user=self.user,
        )

        season_one_item = Item.objects.create(
            media_id=self.anime_series_item.media_id,
            source=self.anime_series_item.source,
            media_type=MediaTypes.ANIME_SEASON.value,
            title=self.anime_series_item.title,
            season_number=1,
        )
        AnimeSeason.objects.create(
            item=season_one_item,
            related_series=anime_series,
            user=self.user,
            status=Status.PLANNING.value,
        )
        # .update() bypasses save(), which would otherwise fire a real
        # get_media_metadata call for the COMPLETED-status branch.
        AnimeSeries.objects.filter(id=anime_series.id).update(
            status=Status.COMPLETED.value,
        )
        AnimeSeason.objects.filter(item=season_one_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Event.objects.create(
            item=season_one_item,
            content_number=1,
            datetime=date_parser("2025-01-20"),
        )

        mock_series.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1},
                    {"season_number": 2},
                ],
            },
        }
        mock_series_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2010-01-20"},
                ],
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_anime_series(self.anime_series_item, events_bulk)

        anime_series.refresh_from_db()
        self.assertEqual(anime_series.status, Status.COMPLETED.value)
        self.assertFalse(
            AnimeSeason.objects.filter(
                item__media_id=self.anime_series_item.media_id,
                item__source=self.anime_series_item.source,
                item__season_number=2,
                user=self.user,
            ).exists(),
        )
