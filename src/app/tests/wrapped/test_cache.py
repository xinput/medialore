"""Tests for the cached Wrapped year data."""

import datetime as dt
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.models import (
    TV,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.wrapped import cache as wrapped_cache
from app.wrapped.build import WRAPPED_DATA_VERSION, build_year
from app.wrapped.time_machine import time_machine

User = get_user_model()
BERLIN = ZoneInfo("Europe/Berlin")
# A warm time machine over 5 past years ran 12 queries (all in active_years);
# pinned with a small margin.
WARM_TIME_MACHINE_QUERIES = 14


def local(*args):
    """Return an aware datetime in the test's server timezone."""
    return dt.datetime(*args, tzinfo=BERLIN)


@override_settings(TIME_ZONE="Europe/Berlin")
class WrappedCacheTests(TestCase):
    """get_year(), fingerprint() and active_years()."""

    def setUp(self):
        """Create a user, silence network hooks and empty the cache."""
        cache.clear()
        self.user = User.objects.create_user(username="wrapped")
        self.other = User.objects.create_user(username="other")
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        # Recompute the fingerprint on every open unless a test turns it on.
        patch.object(wrapped_cache, "FINGERPRINT_MEMO_SECONDS", 0).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(cache.clear)
        self.next_id = 0

    def _item(self, media_type, **extra):
        self.next_id += 1
        return Item.objects.create(
            media_id=str(self.next_id),
            source=Sources.MANUAL.value,
            media_type=media_type,
            title=f"{media_type} {self.next_id}",
            **extra,
        )

    def _movie(self, end_date, user=None, **extra):
        movie = Movie(
            user=user or self.user,
            item=self._item(MediaTypes.MOVIE.value, **extra),
            status=Status.COMPLETED.value,
            end_date=end_date,
        )
        movie._history_date = end_date
        movie.save()
        return movie

    def _show(self):
        tv_item = self._item(MediaTypes.TV.value)
        tv = TV(user=self.user, item=tv_item, status=Status.IN_PROGRESS.value)
        TV.save_base(tv)
        season_item = Item.objects.create(
            media_id=tv_item.media_id,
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
        return tv, season

    def _watch(self, season, end_date, number):
        item = Item.objects.create(
            media_id=season.item.media_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="ep",
            season_number=1,
            episode_number=number,
        )
        return Episode.objects.bulk_create(
            [Episode(item=item, related_season=season, end_date=end_date)],
        )[0]

    def _get_counting_builds(self, year):
        with patch.object(wrapped_cache, "build_year", wraps=build_year) as build:
            data = wrapped_cache.get_year(self.user, year)
        return data, build.call_count

    def test_past_year_second_call_hits_cache(self):
        """A past year is built once, then served from the cache."""
        self._movie(local(2025, 3, 1, 20))

        _, first = self._get_counting_builds(2025)
        data, second = self._get_counting_builds(2025)

        self.assertEqual(first, 2)  # 2025 and, for its comparison, 2024
        self.assertEqual(second, 0)
        self.assertEqual(data["year"], 2025)
        key = f"wrapped:v{WRAPPED_DATA_VERSION}:{self.user.pk}:2025"
        self.assertEqual(set(cache.get(key)), {"fingerprint", "data", "checked_at"})

    def test_new_episode_watch_rebuilds(self):
        """A new episode watch in a past year changes the fingerprint."""
        _, season = self._show()
        self._watch(season, local(2025, 3, 1, 20), 1)
        self._get_counting_builds(2025)

        self._watch(season, local(2025, 3, 2, 20), 2)
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_watch_in_other_year_does_not_rebuild(self):
        """Activity outside the year leaves its cache alone."""
        self._movie(local(2025, 3, 1, 20))
        self._get_counting_builds(2025)

        self._movie(local(2023, 3, 1, 20))
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 0)

    def test_other_users_activity_does_not_rebuild(self):
        """Another user's activity never changes this user's fingerprint."""
        self._movie(local(2025, 3, 1, 20))
        self._get_counting_builds(2025)

        self._movie(local(2025, 4, 1, 20), user=self.other)
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 0)

    def test_score_edit_rebuilds(self):
        """A later score edit on a row with activity in the year rebuilds."""
        movie = self._movie(local(2025, 3, 1, 20))
        self._get_counting_builds(2025)

        movie.score = 9
        movie._history_date = local(2026, 2, 1, 10)
        movie.save()
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_show_score_edit_rebuilds(self):
        """A score edit on the show of a watched episode rebuilds."""
        tv, season = self._show()
        self._watch(season, local(2025, 3, 1, 20), 1)
        self._get_counting_builds(2025)

        tv.score = 8
        tv._history_date = timezone.now() + dt.timedelta(minutes=5)
        tv.save()
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_backfill_rebuilds(self):
        """Setting facts_checked_at on an involved item rebuilds."""
        movie = self._movie(local(2025, 3, 1, 20))
        self._get_counting_builds(2025)

        Item.objects.filter(pk=movie.item_id).update(facts_checked_at=timezone.now())
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_episode_item_backfill_rebuilds(self):
        """Setting facts_checked_at on an episode item rebuilds."""
        _, season = self._show()
        episode = self._watch(season, local(2025, 3, 1, 20), 1)
        self._get_counting_builds(2025)

        Item.objects.filter(pk=episode.item_id).update(facts_checked_at=timezone.now())
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_facts_restamp_does_not_rebuild(self):
        """A retry that finds nothing new (only facts_checked_at moves) is ignored."""
        movie = self._movie(local(2025, 3, 1, 20), facts_checked_at=local(2026, 1, 1))
        self._get_counting_builds(2025)

        Item.objects.filter(pk=movie.item_id).update(facts_checked_at=timezone.now())
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 0)

    def test_runtime_fill_rebuilds(self):
        """A backfill that finds a runtime for an involved item rebuilds."""
        movie = self._movie(local(2025, 3, 1, 20), facts_checked_at=local(2026, 1, 1))
        self._get_counting_builds(2025)

        Item.objects.filter(pk=movie.item_id).update(runtime_minutes=95)
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_genres_fill_rebuilds(self):
        """A backfill that finds genres for an involved item rebuilds."""
        movie = self._movie(local(2025, 3, 1, 20), facts_checked_at=local(2026, 1, 1))
        self._get_counting_builds(2025)

        Item.objects.filter(pk=movie.item_id).update(genres=["Drama"])
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_later_show_progress_does_not_rebuild(self):
        """A later save of a watched show without a score change keeps the year."""
        tv, season = self._show()
        self._watch(season, local(2025, 3, 1, 20), 1)
        self._get_counting_builds(2025)

        tv.status = Status.COMPLETED.value
        tv._history_date = timezone.now() + dt.timedelta(minutes=5)
        tv.save()
        season._history_date = timezone.now() + dt.timedelta(minutes=5)
        season.save()
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 0)

    def test_episode_end_date_edit_rebuilds(self):
        """Moving a watch to another day of the same year rebuilds."""
        _, season = self._show()
        episode = self._watch(season, local(2025, 3, 1, 20), 1)
        self._get_counting_builds(2025)

        episode.end_date = local(2025, 3, 5, 20)
        Episode.save_base(episode)
        _, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 1)

    def test_previous_year_minutes_follow_last_year(self):
        """A past year compares against last year's current cached hours."""
        earlier = self._movie(local(2024, 3, 1, 20), runtime_minutes=120)
        self._movie(local(2025, 3, 1, 20), runtime_minutes=90)
        self.assertEqual(
            wrapped_cache.get_year(self.user, 2025)["previous_year_minutes"],
            120,
        )

        Item.objects.filter(pk=earlier.item_id).update(runtime_minutes=200)
        data, builds = self._get_counting_builds(2025)

        self.assertEqual(data["previous_year_minutes"], 200)
        self.assertEqual(builds, 1)  # only 2024 is rebuilt

    def test_previous_year_minutes_none_without_hours(self):
        """Last year without an hours slide gives None."""
        self._movie(local(2024, 3, 1, 20), runtime_minutes=30)
        self._movie(local(2025, 3, 1, 20), runtime_minutes=90)

        data = wrapped_cache.get_year(self.user, 2025)

        self.assertIsNone(data["previous_year_minutes"])

    def test_disabled_type_is_ignored(self):
        """Activity of a disabled media type does not move the fingerprint."""
        self.user.movie_enabled = False
        self.user.save()
        before = wrapped_cache.fingerprint(self.user, 2025)

        self._movie(local(2025, 3, 1, 20))

        self.assertEqual(wrapped_cache.fingerprint(self.user, 2025), before)

    def test_fingerprint_shape_and_query_count(self):
        """The fingerprint has ten parts; queries do not grow with the rows."""
        self._movie(local(2025, 3, 1, 20))

        with CaptureQueriesContext(connection) as one:
            fingerprint = wrapped_cache.fingerprint(self.user, 2025)
        for day in range(2, 6):
            self._movie(local(2025, 3, day, 20))
        with CaptureQueriesContext(connection) as many:
            wrapped_cache.fingerprint(self.user, 2025)

        # count, 5 item facts, scored rows, score sum, episode history (2)
        self.assertEqual(fingerprint, [1, 0, 0, 0, 0, 1, 0, "0", 0, None])
        self.assertEqual(len(one), len(many))

    def test_current_year_expires_after_six_hours(self):
        """The current year is cached with a 6 hour timeout."""
        year = timezone.localdate().year
        with patch.object(cache, "set", wraps=cache.set) as cache_set:
            wrapped_cache.get_year(self.user, year)

        self.assertEqual(cache_set.call_args.kwargs["timeout"], 21600)

    def test_year_rollover_rebuilds_non_partial(self):
        """A cached current year is rebuilt as a finished year after New Year."""
        self._movie(local(2026, 3, 1, 20))
        with patch("django.utils.timezone.now", return_value=local(2026, 12, 31, 20)):
            partial = wrapped_cache.get_year(self.user, 2026)
        self.assertTrue(partial["partial"])

        with patch("django.utils.timezone.now", return_value=local(2027, 1, 1, 1)):
            data = wrapped_cache.get_year(self.user, 2026)
            again = wrapped_cache.get_year(self.user, 2026)

        self.assertFalse(data["partial"])
        self.assertEqual(again, data)

    def test_old_shaped_entry_is_ignored_for_past_year(self):
        """A bare data dict under the past-year key is rebuilt, not a crash."""
        key = wrapped_cache.cache_key(self.user, 2020)
        cache.set(key, {"partial": True, "year": 2020})

        data = wrapped_cache.get_year(self.user, 2020)

        self.assertFalse(data["partial"])

    def test_past_year_has_long_timeout(self):
        """A past year is kept for 180 days."""
        with patch.object(cache, "set", wraps=cache.set) as cache_set:
            wrapped_cache.get_year(self.user, 2020)

        self.assertEqual(cache_set.call_args.kwargs["timeout"], 180 * 24 * 3600)

    def test_fingerprint_memo(self):
        """A past year checked within 5 minutes skips the fingerprint."""
        self._movie(local(2025, 3, 1, 20))
        with patch.object(wrapped_cache, "FINGERPRINT_MEMO_SECONDS", 300):
            wrapped_cache.get_year(self.user, 2025)
            start = time.time()
            with patch.object(
                wrapped_cache,
                "fingerprint",
                wraps=wrapped_cache.fingerprint,
            ) as fingerprint:
                with patch("app.wrapped.cache.time.time", return_value=start + 299):
                    wrapped_cache.get_year(self.user, 2025)
                memo_calls = fingerprint.call_count
                with patch("app.wrapped.cache.time.time", return_value=start + 301):
                    wrapped_cache.get_year(self.user, 2025)

        self.assertEqual(memo_calls, 0)
        self.assertEqual(fingerprint.call_count, 2)  # 2025 and 2024

    def test_build_lock_waits_for_other_build(self):
        """While another request builds the year, wait for its entry."""
        year = timezone.localdate().year
        key = f"{wrapped_cache.cache_key(self.user, year)}:partial"
        cache.add(f"{key}:lock", 1)
        built = {"year": year, "partial": True, "marker": True}

        def other_request_finishes(_seconds):
            cache.set(key, built)

        with patch.object(wrapped_cache.time, "sleep", other_request_finishes):
            data, builds = self._get_counting_builds(year)

        self.assertEqual(builds, 0)
        self.assertEqual(data, built)

    def test_build_lock_falls_back_to_building(self):
        """A lock that never yields an entry ends in an own build."""
        cache.add(f"{wrapped_cache.cache_key(self.user, 2025)}:lock", 1)

        with patch.object(wrapped_cache.time, "sleep") as sleep:
            data, builds = self._get_counting_builds(2025)

        self.assertEqual(builds, 2)  # 2025 after waiting, 2024 straight away
        self.assertEqual(data["year"], 2025)
        self.assertAlmostEqual(
            sum(c.args[0] for c in sleep.call_args_list),
            10,
            delta=0.5,
        )

    def test_build_lock_released(self):
        """The lock is released after a build, also a failed one."""
        lock = f"{wrapped_cache.cache_key(self.user, 2025)}:lock"
        wrapped_cache.get_year(self.user, 2025)
        self.assertIsNone(cache.get(lock))

        cache.clear()
        with (
            patch.object(wrapped_cache, "build_year", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            wrapped_cache.get_year(self.user, 2025)
        self.assertIsNone(cache.get(lock))

    def test_warm_time_machine_query_count(self):
        """A warm time machine over 5 past years stays under a query budget."""
        for year in range(2020, 2026):
            self._movie(local(year, 3, 1, 20), runtime_minutes=120)
        with patch.object(wrapped_cache, "FINGERPRINT_MEMO_SECONDS", 300):
            entries = time_machine(self.user, 2025)
            with CaptureQueriesContext(connection) as queries:
                again = time_machine(self.user, 2025)

        self.assertEqual(len(entries), 5)
        self.assertEqual(again, entries)
        self.assertLessEqual(len(queries), WARM_TIME_MACHINE_QUERIES)

    def test_active_years(self):
        """active_years() lists years with activity, newest first, local time."""
        self._movie(local(2023, 5, 1, 20))
        self._movie(local(2025, 5, 1, 20))
        # 2026-01-01 00:30 Berlin is 2025-12-31 23:30 UTC but belongs to 2026.
        self._movie(local(2026, 1, 1, 0, 30))
        self._movie(local(2022, 5, 1, 20), user=self.other)

        self.assertEqual(wrapped_cache.active_years(self.user), [2026, 2025, 2023])
        self.assertEqual(wrapped_cache.active_years(self.other), [2022])

    def test_active_years_skip_baseline_history(self):
        """An import's first history record does not make its year active."""
        game = Game(
            user=self.user,
            item=self._item(MediaTypes.GAME.value),
            status=Status.IN_PROGRESS.value,
            progress=600,
        )
        game._history_date = local(2022, 5, 1, 20)
        game.save()
        self.assertEqual(wrapped_cache.active_years(self.user), [])

        game.progress = 660
        game._history_date = local(2024, 5, 1, 20)
        game.save()

        self.assertEqual(wrapped_cache.active_years(self.user), [2024])

    def test_active_years_empty(self):
        """A user with no activity has no active years."""
        self.assertEqual(wrapped_cache.active_years(self.user), [])
