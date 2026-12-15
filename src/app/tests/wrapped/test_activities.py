"""Tests for collecting a year's Wrapped activities."""

import datetime as dt
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from app.models import (
    TV,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Book,
    Comic,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.models import Anime as FlatAnime
from app.wrapped.activities import collect, progress_gains
from app.wrapped.period import year_range

User = get_user_model()
BERLIN = ZoneInfo("Europe/Berlin")


def local(*args):
    """Return an aware datetime in the test's server timezone."""
    return dt.datetime(*args, tzinfo=BERLIN)


class YearRangeTests(TestCase):
    """year_range() builds the local-time year boundaries."""

    @override_settings(TIME_ZONE="Europe/Berlin")
    def test_past_year_is_complete(self):
        """A past year spans Jan 1 to Jan 1 in local time and is not partial."""
        start, end, partial = year_range(2025, now=local(2026, 6, 1, 12))

        self.assertEqual(start, local(2025, 1, 1))
        self.assertEqual(end, local(2026, 1, 1))
        self.assertFalse(partial)

    @override_settings(TIME_ZONE="Europe/Berlin")
    def test_current_year_is_partial_and_ends_now(self):
        """The current year ends at now and is partial."""
        now = local(2026, 12, 15, 9, 30)

        start, end, partial = year_range(2026, now=now)

        self.assertEqual(start, local(2026, 1, 1))
        self.assertEqual(end, now)
        self.assertTrue(partial)


@override_settings(TIME_ZONE="Europe/Berlin")
class CollectActivitiesTests(TestCase):
    """collect() turns a user's tracked media into dated activities."""

    def setUp(self):
        """Create a user and block every network-bound model hook."""
        self.user = User.objects.create_user(username="wrapped")
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.start, self.end, _ = year_range(2026, now=local(2027, 6, 1))
        self.next_id = 0

    # -- fixtures -----------------------------------------------------------

    def _item(self, media_type, runtime=None, **extra):
        self.next_id += 1
        return Item.objects.create(
            media_id=str(self.next_id),
            source=Sources.MANUAL.value,
            media_type=media_type,
            title=f"{media_type} {self.next_id}",
            runtime_minutes=runtime,
            **extra,
        )

    def _media(self, model, item, at, **fields):
        """Create a media row whose first history record is dated ``at``."""
        fields.setdefault("status", Status.IN_PROGRESS.value)
        media = model(user=self.user, item=item, **fields)
        media._history_date = at
        media.save()
        return media

    def _update(self, media, at, **fields):
        """Save new field values with a history record dated ``at``."""
        for name, value in fields.items():
            setattr(media, name, value)
        media._history_date = at
        media.save()

    def _show(self, episodes=1, runtime=45):
        """Create a TV show with one season and ``episodes`` episode items."""
        tv_item = self._item(MediaTypes.TV.value)
        media_id = tv_item.media_id
        tv = TV(user=self.user, item=tv_item, status=Status.IN_PROGRESS.value)
        TV.save_base(tv)
        season_item = Item.objects.create(
            media_id=media_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title=tv_item.title,
            season_number=1,
        )
        season = Season(
            user=self.user,
            item=season_item,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        Season.save_base(season)
        episode_items = [
            Item.objects.create(
                media_id=media_id,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=tv_item.title,
                season_number=1,
                episode_number=number,
                runtime_minutes=runtime,
            )
            for number in range(1, episodes + 1)
        ]
        return tv_item, season, episode_items

    def _watch(self, season, episode_item, end_date):
        return Episode.objects.bulk_create(
            [Episode(item=episode_item, related_season=season, end_date=end_date)],
        )[0]

    def _collect(self):
        return collect(self.user, self.start, self.end)

    # -- tests --------------------------------------------------------------

    def test_year_boundary_local_time(self):
        """Episodes are split into years by local time, not UTC."""
        _, season, (first, second) = self._show(episodes=2)
        # 2025-12-31 23:30 Berlin == 22:30 UTC -> belongs to 2025.
        self._watch(season, first, dt.datetime(2025, 12, 31, 22, 30, tzinfo=dt.UTC))
        # 2026-01-01 00:30 Berlin == 2025-12-31 23:30 UTC -> belongs to 2026.
        self._watch(season, second, dt.datetime(2025, 12, 31, 23, 30, tzinfo=dt.UTC))

        activities_2026 = self._collect()
        start_2025, end_2025, _ = year_range(2025, now=local(2027, 6, 1))
        activities_2025 = collect(self.user, start_2025, end_2025)

        self.assertEqual([a.item for a in activities_2026], [second])
        self.assertEqual(activities_2026[0].at, local(2026, 1, 1, 0, 30))
        self.assertEqual([a.item for a in activities_2025], [first])

    def test_episode_rewatch_counts_twice(self):
        """Two watches of the same episode in the year are two activities."""
        tv_item, season, (episode_item,) = self._show(runtime=42)
        self._watch(season, episode_item, local(2026, 2, 1, 21))
        self._watch(season, episode_item, local(2026, 5, 1, 21))

        activities = self._collect()

        self.assertEqual(len(activities), 2)
        for activity in activities:
            self.assertEqual(activity.kind, "episode")
            self.assertEqual(activity.item, episode_item)
            self.assertEqual(activity.parent_item, tv_item)
            self.assertEqual(activity.minutes, 42)
            self.assertEqual(activity.units, 1)
            self.assertEqual(activity.media_type, MediaTypes.EPISODE.value)
            self.assertFalse(activity.finished)
        self.assertLess(activities[0].at, activities[1].at)

    def test_anime_episode_is_episode_kind(self):
        """TVDB anime episodes count as episodes with the series as parent."""
        series_item = self._item(MediaTypes.ANIME_SERIES.value)
        series = AnimeSeries(
            user=self.user,
            item=series_item,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)
        season = AnimeSeason(
            user=self.user,
            related_series=series,
            status=Status.IN_PROGRESS.value,
            item=Item.objects.create(
                media_id=series_item.media_id,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.ANIME_SEASON.value,
                title=series_item.title,
                season_number=1,
            ),
        )
        AnimeSeason.save_base(season)
        episode_item = Item.objects.create(
            media_id=series_item.media_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title=series_item.title,
            season_number=1,
            episode_number=1,
            runtime_minutes=24,
        )
        AnimeEpisode.objects.bulk_create(
            [
                AnimeEpisode(
                    item=episode_item,
                    related_season=season,
                    end_date=local(2026, 4, 2, 20),
                ),
            ],
        )

        (activity,) = self._collect()

        self.assertEqual(activity.kind, "episode")
        self.assertEqual(activity.media_type, MediaTypes.ANIME_EPISODE.value)
        self.assertEqual(activity.parent_item, series_item)
        self.assertEqual(activity.minutes, 24)

    def test_episode_without_end_date_ignored(self):
        """An episode row without an end_date has no time and is skipped."""
        _, season, (episode_item,) = self._show()
        self._watch(season, episode_item, None)

        self.assertEqual(self._collect(), [])

    def test_movie_repeat_rows_count(self):
        """Every movie row with an end_date in the year is one watch."""
        item = self._item(MediaTypes.MOVIE.value, runtime=120)
        for month in (3, 9):
            self._media(
                Movie,
                item,
                local(2026, month, 1, 20),
                status=Status.COMPLETED.value,
                end_date=local(2026, month, 1, 20),
            )
        self._media(
            Movie,
            item,
            local(2025, 3, 1, 20),
            status=Status.COMPLETED.value,
            end_date=local(2025, 3, 1, 20),
        )

        activities = self._collect()

        self.assertEqual([a.kind for a in activities], ["movie", "movie"])
        self.assertEqual([a.minutes for a in activities], [120, 120])
        self.assertEqual([a.units for a in activities], [1, 1])

    def test_game_first_history_is_baseline(self):
        """Lifetime playtime of an import is a baseline, not 2026 playtime."""
        item = self._item(MediaTypes.GAME.value)
        game = self._media(Game, item, local(2026, 3, 1, 10), progress=6000)
        self._update(game, local(2026, 3, 2, 22), progress=6120)

        (activity,) = self._collect()

        self.assertEqual(activity.kind, "game")
        self.assertEqual(activity.minutes, 120)
        self.assertEqual(activity.units, 1)
        self.assertEqual(activity.at, local(2026, 3, 2, 22))
        self.assertEqual(activity.media_pk, game.pk)
        self.assertFalse(activity.finished)

    def test_game_gain_spanning_years(self):
        """Only the gains recorded inside the year count for it."""
        item = self._item(MediaTypes.GAME.value)
        game = self._media(Game, item, local(2025, 6, 1, 10), progress=0)
        self._update(game, local(2025, 7, 1, 10), progress=60)
        self._update(game, local(2026, 2, 1, 10), progress=180)

        activities = self._collect()

        self.assertEqual(sum(a.minutes for a in activities), 120)
        self.assertEqual(
            progress_gains(Game.objects.filter(user=self.user), self.start, self.end),
            {game.pk: [(local(2026, 2, 1, 10), 120)]},
        )

    def test_progress_decrease_is_not_a_gain(self):
        """Lowering progress never produces a negative or positive gain."""
        item = self._item(MediaTypes.GAME.value)
        game = self._media(Game, item, local(2026, 1, 5, 10), progress=100)
        self._update(game, local(2026, 1, 6, 10), progress=40)
        self._update(game, local(2026, 1, 7, 10), progress=70)

        gains = progress_gains(
            Game.objects.filter(user=self.user),
            self.start,
            self.end,
        )

        self.assertEqual(gains, {game.pk: [(local(2026, 1, 7, 10), 30)]})

    def test_game_finished_without_gain_counts_as_played(self):
        """A game finished in the year counts even with no playtime gained."""
        item = self._item(MediaTypes.GAME.value)
        self._media(
            Game,
            item,
            local(2026, 8, 1, 18),
            progress=300,
            status=Status.COMPLETED.value,
            end_date=local(2026, 8, 1, 18),
        )

        (activity,) = self._collect()

        self.assertEqual(activity.kind, "game")
        self.assertTrue(activity.finished)
        self.assertIsNone(activity.minutes)
        self.assertEqual(activity.units, 0)

    def test_flat_anime_episodes_times_runtime(self):
        """Flat anime: episodes gained times per-episode runtime."""
        item = self._item(MediaTypes.ANIME.value, runtime=24)
        anime = self._media(FlatAnime, item, local(2026, 1, 10, 10), progress=2)
        self._update(anime, local(2026, 4, 10, 23), progress=12)

        (activity,) = self._collect()

        self.assertEqual(activity.kind, "anime")
        self.assertEqual(activity.units, 10)
        self.assertEqual(activity.minutes, 240)

    def test_flat_anime_without_runtime_has_unknown_minutes(self):
        """No runtime means unknown minutes, never invented ones."""
        item = self._item(MediaTypes.ANIME.value)
        anime = self._media(FlatAnime, item, local(2026, 1, 10, 10), progress=0)
        self._update(anime, local(2026, 1, 11, 10), progress=3)

        (activity,) = self._collect()

        self.assertEqual(activity.units, 3)
        self.assertIsNone(activity.minutes)

    def test_book_pages_and_finish(self):
        """Books: page gains by the delta rule plus a finish activity."""
        item = self._item(MediaTypes.BOOK.value)
        book = self._media(Book, item, local(2026, 1, 3, 9), progress=0)
        self._update(book, local(2026, 1, 20, 21), progress=150)
        self._update(
            book,
            local(2026, 2, 2, 21),
            progress=320,
            status=Status.COMPLETED.value,
            end_date=local(2026, 2, 2, 21, 30),
        )

        activities = self._collect()
        pages = [a for a in activities if not a.finished]
        finishes = [a for a in activities if a.finished]

        self.assertEqual({a.kind for a in activities}, {"book"})
        self.assertEqual([a.units for a in pages], [150, 170])
        self.assertTrue(all(a.minutes is None for a in activities))
        self.assertEqual(len(finishes), 1)
        self.assertEqual(finishes[0].at, local(2026, 2, 2, 21, 30))
        self.assertEqual(finishes[0].units, 0)

    def test_comic_finish_counts_once(self):
        """A comic finished in the year is one unit without minutes."""
        item = self._item(MediaTypes.COMIC.value)
        self._media(
            Comic,
            item,
            local(2026, 5, 5, 12),
            status=Status.COMPLETED.value,
            end_date=local(2026, 5, 5, 12),
        )

        (activity,) = self._collect()

        self.assertEqual(activity.kind, "comic")
        self.assertEqual(activity.units, 1)
        self.assertIsNone(activity.minutes)
        self.assertTrue(activity.finished)

    def test_disabled_media_type_excluded(self):
        """With TV disabled, existing episode rows produce no activity."""
        _, season, (episode_item,) = self._show()
        self._watch(season, episode_item, local(2026, 3, 3, 20))
        movie_item = self._item(MediaTypes.MOVIE.value, runtime=90)
        self._media(
            Movie,
            movie_item,
            local(2026, 3, 4, 20),
            status=Status.COMPLETED.value,
            end_date=local(2026, 3, 4, 20),
        )
        self.user.tv_enabled = False
        self.user.save()

        activities = self._collect()

        self.assertEqual([a.kind for a in activities], ["movie"])

    def test_midnight_date_untimed(self):
        """An end_date at exactly local midnight is a date, not a time."""
        _, season, (first, second) = self._show(episodes=2)
        self._watch(season, first, local(2026, 3, 1))
        self._watch(season, second, local(2026, 3, 1, 21, 15))

        untimed, timed = self._collect()

        self.assertFalse(untimed.timed)
        self.assertTrue(timed.timed)

    def test_query_count_is_bounded(self):
        """Collection runs a fixed number of queries, not one per row."""
        for _ in range(3):
            _, season, episode_items = self._show(episodes=10)
            for number, episode_item in enumerate(episode_items, start=1):
                self._watch(season, episode_item, local(2026, 3, number, 20))
        for number in range(5):
            self._media(
                Movie,
                self._item(MediaTypes.MOVIE.value, runtime=100),
                local(2026, 4, number + 1, 20),
                status=Status.COMPLETED.value,
                end_date=local(2026, 4, number + 1, 20),
            )
        for number in range(2):
            game = self._media(
                Game,
                self._item(MediaTypes.GAME.value),
                local(2026, 5, number + 1, 10),
                progress=10,
            )
            self._update(game, local(2026, 5, number + 2, 10), progress=70)
        user = User.objects.get(pk=self.user.pk)

        with CaptureQueriesContext(connection) as context:
            activities = collect(user, self.start, self.end)
            for activity in activities:
                _ = activity.item.title
                if activity.parent_item is not None:
                    _ = activity.parent_item.title

        self.assertLessEqual(len(context.captured_queries), 15)
        self.assertEqual(len(activities), 3 * 10 + 5 + 2)
