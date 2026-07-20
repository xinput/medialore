from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import (
    TV,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
    _compute_rollup_status,
    _is_season_unreleased,
    recompute_anime_series_status,
    recompute_tv_status,
)
from events.models import Event


def make_season(user, tv, season_number, status):
    """Build an unsaved-then-saved Season for rollup tests."""
    item = Item.objects.create(
        media_id=tv.item.media_id,
        source=Sources.TMDB.value,
        media_type=MediaTypes.SEASON.value,
        title="Test Show",
        season_number=season_number,
    )
    season = Season(item=item, user=user, related_tv=tv, status=status)
    Season.save_base(season)
    return season


class ComputeRollupStatusTests(TestCase):
    """Test the pure priority-order logic in _compute_rollup_status."""

    def setUp(self):
        """Create a user and TV shell (status irrelevant - not under test)."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        self.tv = TV(item=tv_item, user=self.user, status=Status.PLANNING.value)
        TV.save_base(self.tv)

    def test_no_seasons_is_planning(self):
        """Zero seasons rolls up to Planning."""
        self.assertEqual(_compute_rollup_status([]), Status.PLANNING.value)

    def test_all_completed_is_completed(self):
        """Every real season Completed rolls up to Completed."""
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            make_season(self.user, self.tv, 2, Status.COMPLETED.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.COMPLETED.value)

    def test_one_in_progress_wins_over_everything(self):
        """In Progress outranks every other status."""
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            make_season(self.user, self.tv, 2, Status.IN_PROGRESS.value),
            make_season(self.user, self.tv, 3, Status.DROPPED.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.IN_PROGRESS.value)

    def test_paused_outranks_dropped_and_completed(self):
        """Paused wins when nothing is In Progress."""
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            make_season(self.user, self.tv, 2, Status.PAUSED.value),
            make_season(self.user, self.tv, 3, Status.DROPPED.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.PAUSED.value)

    def test_dropped_outranks_completed(self):
        """A single dropped season drops the whole rollup."""
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            make_season(self.user, self.tv, 2, Status.DROPPED.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.DROPPED.value)

    def test_specials_season_zero_is_ignored(self):
        """Season 0 (specials) never participates in the rollup."""
        seasons = [
            make_season(self.user, self.tv, 0, Status.IN_PROGRESS.value),
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.COMPLETED.value)

    def test_unreleased_planning_season_does_not_block_completed(self):
        """An announced-but-unaired season must not block Completed.

        (Mushoku Tensei case.)
        """
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            make_season(self.user, self.tv, 2, Status.COMPLETED.value),
            make_season(self.user, self.tv, 3, Status.PLANNING.value),
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.COMPLETED.value)

    def test_planning_season_with_aired_event_does_block_completed(self):
        """A Planning season that has actually started airing still blocks Completed."""
        season3 = make_season(self.user, self.tv, 3, Status.PLANNING.value)
        Event.objects.create(
            item=season3.item,
            content_number=1,
            datetime=datetime(2020, 1, 1, tzinfo=UTC),
        )
        seasons = [
            make_season(self.user, self.tv, 1, Status.COMPLETED.value),
            season3,
        ]
        self.assertEqual(_compute_rollup_status(seasons), Status.PLANNING.value)

    def test_planning_season_with_only_future_episode_rows_is_still_excluded(self):
        """A season with local Episode rows but only future-dated Events is unreleased.

        Regression guard: exclusion must key off the Event calendar (air dates),
        not off whether Episode rows already exist locally (e.g. from an early
        Trakt/Plex watch ahead of the official air date).
        """
        season2 = make_season(self.user, self.tv, 2, Status.PLANNING.value)
        episode_item = Item.objects.create(
            media_id=self.tv.item.media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test Show",
            season_number=2,
            episode_number=1,
        )
        Episode.objects.bulk_create(
            [Episode(item=episode_item, related_season=season2, end_date=None)],
        )
        Event.objects.create(
            item=season2.item,
            content_number=1,
            datetime=datetime(2999, 1, 1, tzinfo=UTC),
        )
        seasons = [make_season(self.user, self.tv, 1, Status.COMPLETED.value), season2]
        self.assertEqual(_compute_rollup_status(seasons), Status.COMPLETED.value)

    def test_all_excluded_is_planning(self):
        """If every real season is excluded, rollup falls back to Planning."""
        seasons = [make_season(self.user, self.tv, 1, Status.PLANNING.value)]
        self.assertEqual(_compute_rollup_status(seasons), Status.PLANNING.value)


class IsSeasonUnreleasedTests(TestCase):
    """Test the Event-backed unreleased check directly."""

    def setUp(self):
        """Create a user, TV, and one Planning season with no events yet."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        self.tv = TV(item=tv_item, user=self.user, status=Status.PLANNING.value)
        TV.save_base(self.tv)
        self.season = make_season(self.user, self.tv, 1, Status.PLANNING.value)

    def test_non_planning_season_is_never_unreleased(self):
        """Only Planning seasons are eligible for the unreleased exclusion."""
        self.season.status = Status.IN_PROGRESS.value
        self.assertFalse(_is_season_unreleased(self.season))

    def test_planning_with_no_events_is_unreleased(self):
        """No calendar data at all defaults to unreleased."""
        self.assertTrue(_is_season_unreleased(self.season))

    def test_planning_with_future_event_only_is_unreleased(self):
        """A future-dated event alone does not count as aired."""
        Event.objects.create(
            item=self.season.item,
            content_number=1,
            datetime=timezone.now() + timedelta(days=30),
        )
        self.assertTrue(_is_season_unreleased(self.season))

    def test_planning_with_past_event_is_not_unreleased(self):
        """A past-dated event means the season has actually aired."""
        Event.objects.create(
            item=self.season.item,
            content_number=1,
            datetime=timezone.now() - timedelta(days=1),
        )
        self.assertFalse(_is_season_unreleased(self.season))


class RecomputeTvStatusTests(TestCase):
    """Test recompute_tv_status persistence behavior."""

    def setUp(self):
        """Create a user and a Completed TV with one Completed season."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        self.tv = TV(item=tv_item, user=self.user, status=Status.COMPLETED.value)
        TV.save_base(self.tv)
        make_season(self.user, self.tv, 1, Status.COMPLETED.value)

    def test_noop_returns_none_and_does_not_write(self):
        """No change needed -> returns None, status untouched."""
        with patch("app.models.bulk_update_with_history") as mock_bulk_update:
            result = recompute_tv_status(self.tv)

        self.assertIsNone(result)
        mock_bulk_update.assert_not_called()

    def test_change_persists_and_returns_new_status(self):
        """A real change is written via bulk_update_with_history."""
        make_season(self.user, self.tv, 2, Status.IN_PROGRESS.value)

        result = recompute_tv_status(self.tv)

        self.assertEqual(result, Status.IN_PROGRESS.value)
        self.tv.refresh_from_db()
        self.assertEqual(self.tv.status, Status.IN_PROGRESS.value)


def make_anime_season(user, series, season_number, status):
    """Build an unsaved-then-saved AnimeSeason for rollup tests."""
    item = Item.objects.create(
        media_id=series.item.media_id,
        source=Sources.TVDB.value,
        media_type=MediaTypes.ANIME_SEASON.value,
        title="Test Anime",
        season_number=season_number,
    )
    season = AnimeSeason(item=item, user=user, related_series=series, status=status)
    AnimeSeason.save_base(season)
    return season


class RecomputeAnimeSeriesStatusTests(TestCase):
    """Test recompute_anime_series_status persistence behavior."""

    def setUp(self):
        """Create a user and a Completed AnimeSeries with one Completed season."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        series_item = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Test Anime",
        )
        self.series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        AnimeSeries.save_base(self.series)
        make_anime_season(self.user, self.series, 1, Status.COMPLETED.value)

    def test_noop_returns_none(self):
        """No change needed -> returns None."""
        self.assertIsNone(recompute_anime_series_status(self.series))

    def test_change_persists(self):
        """A real change is written and returned."""
        make_anime_season(self.user, self.series, 2, Status.DROPPED.value)

        result = recompute_anime_series_status(self.series)

        self.assertEqual(result, Status.DROPPED.value)
        self.series.refresh_from_db()
        self.assertEqual(self.series.status, Status.DROPPED.value)
