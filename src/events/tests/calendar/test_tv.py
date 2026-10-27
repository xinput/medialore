import datetime as dt
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import requests
from django.core.cache import cache
from django.test import TestCase

from app.models import TV, Item, Season, Status
from events.calendar.helpers import date_parser
from events.calendar.tv import (
    get_episode_datetime,
    get_seasons_to_process,
    get_tvmaze_episode_map,
    get_tvmaze_response,
    process_season_episodes,
    process_tv,
)
from events.models import Event
from events.tests.calendar.utils import CalendarFixturesMixin


class CalendarTVTests(CalendarFixturesMixin, TestCase):
    """Test TV calendar processing."""

    @patch("events.calendar.tv.tmdb.tv")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tvdb.series_air_time", return_value=None)
    def test_process_tv_season(
        self,
        _mock_series_air_time,
        mock_get_tvmaze_episode_map,
        mock_tv_with_seasons,
        mock_tv,
    ):
        """Test processing for a TV season."""
        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1, 2, 3]},
                    {"season_number": 2, "episodes": [1, 2]},
                    {"season_number": 3, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }

        mock_tv_with_seasons.return_value = {
            "season/1": {
                "image": "http://example.com/season1.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": "2008-01-20"},
                    {"episode_number": 2, "air_date": "2008-01-27"},
                    {"episode_number": 3, "air_date": "2008-02-03"},
                ],
                "tvdb_id": "81189",
            },
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2009-01-20"},
                    {"episode_number": 2, "air_date": "2009-01-27"},
                ],
                "tvdb_id": "81189",
            },
            "season/3": {
                "image": "http://example.com/season3.jpg",
                "season_number": 3,
                "episodes": [
                    {"episode_number": 1, "air_date": "2010-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }

        mock_get_tvmaze_episode_map.return_value = {
            "1_1": "2008-01-20T22:00:00+00:00",
            "1_2": "2008-01-27T22:00:00+00:00",
            "1_3": "2008-02-03T22:00:00+00:00",
        }

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        self.assertEqual(len(events_bulk), 6)
        self.assertEqual(events_bulk[0].item, self.season_item)
        self.assertEqual(events_bulk[0].content_number, 1)

        expected_date = dt.datetime.fromisoformat("2008-01-20T22:00:00+00:00")
        self.assertEqual(events_bulk[0].datetime, expected_date)

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.tmdb.tv")
    @patch("events.calendar.tv.tvdb.series_air_time", return_value=None)
    def test_process_tv_reopens_completed_show_with_new_season_as_planning(
        self,
        _mock_series_air_time,
        mock_tv,
        mock_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Completed TV should reopen and create the discovered season as planning."""
        TV.objects.filter(item=self.tv_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Season.objects.filter(item=self.season_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=date_parser("2008-01-20"),
        )

        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1]},
                    {"season_number": 2, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }
        mock_tv_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2027-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        season_two_item = Item.objects.get(
            media_id=self.tv_item.media_id,
            source=self.tv_item.source,
            media_type=self.season_item.media_type,
            season_number=2,
        )
        season_two = Season.objects.get(item=season_two_item, user=self.user)
        tv = TV.objects.get(item=self.tv_item, user=self.user)

        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertEqual(season_two.status, Status.PLANNING.value)
        self.assertEqual(len(events_bulk), 1)

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.tmdb.tv")
    @patch("events.calendar.tv.tvdb.series_air_time", return_value=None)
    def test_process_tv_does_not_reopen_completed_show_for_past_only_season(
        self,
        _mock_series_air_time,
        mock_tv,
        mock_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Past-only seasons should not reopen a completed TV entry."""
        TV.objects.filter(item=self.tv_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Season.objects.filter(item=self.season_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=date_parser("2008-01-20"),
        )

        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1]},
                    {"season_number": 2, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }
        mock_tv_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2010-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        tv = TV.objects.get(item=self.tv_item, user=self.user)
        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertFalse(
            Season.objects.filter(
                item__media_id=self.tv_item.media_id,
                item__source=self.tv_item.source,
                item__season_number=2,
                user=self.user,
            ).exists(),
        )
        self.assertEqual(len(events_bulk), 1)

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_episode_map(self, mock_api_request):
        """Test get_tvmaze_episode_map function."""
        cache.clear()

        mock_api_request.side_effect = [
            {"id": 12345},
            {
                "_embedded": {
                    "episodes": [
                        {
                            "season": 1,
                            "number": 1,
                            "airstamp": "2008-01-20T22:00:00+00:00",
                            "airtime": "22:00",
                        },
                        {
                            "season": 1,
                            "number": 2,
                            "airstamp": "2008-01-27T22:00:00+00:00",
                            "airtime": "22:00",
                        },
                    ],
                },
            },
        ]

        result = get_tvmaze_episode_map("81189")

        self.assertEqual(len(result), 2)
        self.assertIn("1_1", result)
        self.assertIn("1_2", result)
        self.assertEqual(result["1_1"], "2008-01-20T22:00:00+00:00")
        self.assertEqual(result["1_2"], "2008-01-27T22:00:00+00:00")

        cached_result = cache.get("tvmaze_map_v2_81189")
        self.assertEqual(cached_result, result)

        mock_api_request.reset_mock()
        get_tvmaze_episode_map("81189")
        mock_api_request.assert_not_called()

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_episode_map_lookup_failure(self, mock_api_request):
        """Test get_tvmaze_episode_map when lookup fails."""
        cache.clear()
        mock_api_request.return_value = None

        result = get_tvmaze_episode_map("invalid_id")

        self.assertEqual(result, {})
        mock_api_request.assert_called_once()

    def test_get_episode_datetime_falls_back_to_tmdb_air_date(self):
        """TMDB dates should be used when TVMaze has no timestamp."""
        result = get_episode_datetime(
            {"air_date": "2025-01-31"},
            season_number=1,
            episode_number=2,
            tvmaze_map={},
        )

        self.assertEqual(result, date_parser("2025-01-31"))

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_episode_map_skips_episodes_without_airtime(
        self,
        mock_api_request,
    ):
        """TVMaze placeholder airstamps (no airtime) should not be used."""
        cache.clear()
        mock_api_request.side_effect = [
            {"id": 64950},
            {
                "_embedded": {
                    "episodes": [
                        {
                            "season": 1,
                            "number": 5,
                            "airstamp": "2026-10-27T12:00:00+00:00",
                            "airtime": "",
                        },
                        {
                            "season": 1,
                            "number": 6,
                            "airstamp": "2026-10-27T01:00:00+00:00",
                            "airtime": "21:00",
                        },
                    ],
                },
            },
        ]

        result = get_tvmaze_episode_map("426606")

        self.assertEqual(result, {"1_6": "2026-10-27T01:00:00+00:00"})

    def test_get_episode_datetime_uses_tvdb_air_time(self):
        """TVDB series air time should place a date-only TMDB episode."""
        result = get_episode_datetime(
            {"air_date": "2026-10-27"},
            season_number=1,
            episode_number=5,
            tvmaze_map={},
            tvdb_air_time={
                "time": dt.time(21, 0),
                "timezone": "America/New_York",
            },
        )

        self.assertEqual(
            result,
            dt.datetime(2026, 10, 28, 1, 0, tzinfo=ZoneInfo("UTC")),
        )

    def test_get_episode_datetime_prefers_tvmaze_over_tvdb(self):
        """A TVMaze airstamp with a known time should win over TVDB."""
        result = get_episode_datetime(
            {"air_date": "2026-10-27"},
            season_number=1,
            episode_number=5,
            tvmaze_map={"1_5": "2026-10-27T20:00:00+00:00"},
            tvdb_air_time={
                "time": dt.time(21, 0),
                "timezone": "America/New_York",
            },
        )

        self.assertEqual(result, dt.datetime.fromisoformat("2026-10-27T20:00:00+00:00"))

    def test_get_episode_datetime_ignores_tvdb_time_for_partial_date(self):
        """A year-only air date should stay a date-only placeholder."""
        result = get_episode_datetime(
            {"air_date": "2026"},
            season_number=1,
            episode_number=1,
            tvmaze_map={},
            tvdb_air_time={
                "time": dt.time(21, 0),
                "timezone": "America/New_York",
            },
        )

        self.assertEqual(result, date_parser("2026"))

    @patch("events.calendar.tv.tvdb.series_air_time")
    @patch("events.calendar.tv.get_tvmaze_episode_map")
    def test_process_season_episodes_skips_tvdb_when_tvmaze_has_all(
        self,
        mock_get_tvmaze_episode_map,
        mock_series_air_time,
    ):
        """TVDB should only be queried when TVMaze lacks an episode time."""
        mock_get_tvmaze_episode_map.return_value = {
            "1_1": "2008-01-20T22:00:00+00:00",
        }
        metadata = {
            "tvdb_id": "81189",
            "season_number": 1,
            "episodes": [{"episode_number": 1, "air_date": "2008-01-20"}],
        }

        process_season_episodes(self.season_item, metadata, [])

        mock_series_air_time.assert_not_called()

    @patch("events.calendar.tv.tvdb.series_air_time")
    @patch("events.calendar.tv.get_tvmaze_episode_map")
    def test_process_season_episodes_uses_tvdb_when_tvmaze_lacks_time(
        self,
        mock_get_tvmaze_episode_map,
        mock_series_air_time,
    ):
        """Episodes missing from TVMaze should get the TVDB air time."""
        mock_get_tvmaze_episode_map.return_value = {}
        mock_series_air_time.return_value = {
            "time": dt.time(21, 0),
            "timezone": "America/New_York",
        }
        metadata = {
            "tvdb_id": "426606",
            "season_number": 1,
            "episodes": [{"episode_number": 5, "air_date": "2026-10-27"}],
        }
        events_bulk = []

        process_season_episodes(self.season_item, metadata, events_bulk)

        mock_series_air_time.assert_called_once_with("426606")
        self.assertEqual(
            events_bulk[0].datetime,
            dt.datetime(2026, 10, 28, 1, 0, tzinfo=ZoneInfo("UTC")),
        )

    def test_get_episode_datetime_returns_placeholder_for_invalid_date(self):
        """Invalid or missing episode dates should produce a placeholder datetime."""
        result = get_episode_datetime(
            {"air_date": "not-a-date"},
            season_number=1,
            episode_number=2,
            tvmaze_map={},
        )

        self.assertEqual(result, dt.datetime.min.replace(tzinfo=ZoneInfo("UTC")))

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_on_not_found(self, mock_api_request):
        """A 404 from the TVMaze lookup should be tolerated."""
        response = MagicMock()
        response.status_code = requests.codes.not_found
        response.text = "missing"
        mock_api_request.side_effect = requests.exceptions.HTTPError(response=response)

        self.assertEqual(get_tvmaze_response("999"), {})

    @patch("events.calendar.tv.tmdb.tv")
    def test_get_seasons_to_process_returns_empty_when_no_seasons(self, mock_tv):
        """TV metadata without seasons should short-circuit processing."""
        mock_tv.return_value = {"related": {"seasons": []}}

        self.assertEqual(get_seasons_to_process(self.tv_item), [])

    @patch("events.calendar.tv.get_seasons_to_process")
    def test_process_tv_returns_when_no_seasons_need_processing(
        self,
        mock_get_seasons_to_process,
    ):
        """process_tv should stop cleanly when there is nothing new to fetch."""
        mock_get_seasons_to_process.return_value = []

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        self.assertEqual(events_bulk, [])

    def test_process_season_episodes_handles_missing_tvdb_and_episodes(self):
        """A season without TVDB data or episodes should not add events."""
        events_bulk = []
        process_season_episodes(
            self.season_item,
            {
                "season_number": 1,
                "episodes": [],
            },
            events_bulk,
        )

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_when_lookup_has_no_id(
        self,
        mock_api_request,
    ):
        """Lookup responses without a TVMaze id should return an empty mapping."""
        mock_api_request.return_value = {"name": "Breaking Bad"}

        self.assertEqual(get_tvmaze_response("81189"), {})

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_when_episode_fetch_fails(
        self,
        mock_api_request,
    ):
        """Episode fetch errors after a successful lookup should be tolerated."""
        response = MagicMock()
        response.status_code = 500
        response.text = "boom"
        mock_api_request.side_effect = [
            {"id": 12345},
            requests.exceptions.HTTPError(response=response),
        ]

        self.assertEqual(get_tvmaze_response("81189"), {})
