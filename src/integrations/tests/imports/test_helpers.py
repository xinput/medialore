from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from app.models import (
    TV,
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
)
from integrations.imports import (
    helpers,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"
app_mock_path = (
    Path(__file__).resolve().parent.parent.parent.parent / "app" / "tests" / "mock_data"
)


class HelpersTest(TestCase):
    """Test helper functions for imports."""

    def setUp(self):
        """Set up test data."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

    def test_update_season_references(self):
        """Test updating season references with actual TV instances."""
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        # status=Planning on a fresh TV with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - mock it
        # locally here so the rest of the test is unaffected.
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            tv = TV.objects.create(
                item=item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        new_season = Season(
            item=item,
            user=self.user,
            related_tv=TV(item=item, user=self.user),
        )

        helpers.update_season_references([new_season], self.user)

        self.assertEqual(new_season.related_tv.id, tv.id)

    def test_update_episode_references(self):
        """Test updating episode references with actual Season instances."""
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        # status=Planning on a fresh TV with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - mock it
        # locally here so the rest of setUp/tests are unaffected.
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            tv = TV.objects.create(
                item=tv_item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        season_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.PLANNING.value,
        )

        episode_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test Show",
            season_number=1,
            episode_number=1,
        )

        new_episode = Episode(
            item=episode_item,
            related_season=Season(item=season_item, related_tv=tv, user=self.user),
        )

        helpers.update_episode_references([new_episode], self.user)

        self.assertEqual(new_episode.related_season.id, season.id)

    def test_update_animeseason_references(self):
        """Test updating anime season references with actual AnimeSeries instances."""
        item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
        )
        # status=Planning on a fresh AnimeSeries with no seasons triggers
        # _start_planning_season(), which calls get_media_metadata - mock it
        # locally here so the rest of the test is unaffected.
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            series = AnimeSeries.objects.create(
                item=item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        new_season = AnimeSeason(
            item=item,
            user=self.user,
            related_series=AnimeSeries(item=item, user=self.user),
        )

        helpers.update_animeseason_references([new_season], self.user)

        self.assertEqual(new_season.related_series.id, series.id)

    def test_update_animeepisode_references(self):
        """Test updating anime episode refs with actual AnimeSeason instances."""
        series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
        )
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            series = AnimeSeries.objects.create(
                item=series_item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        season_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=1,
        )
        season = AnimeSeason.objects.create(
            item=season_item,
            user=self.user,
            related_series=series,
            status=Status.PLANNING.value,
        )

        episode_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="My Hero Academia",
            season_number=1,
            episode_number=1,
        )

        new_episode = AnimeEpisode(
            item=episode_item,
            related_season=AnimeSeason(
                item=season_item,
                related_series=series,
                user=self.user,
            ),
        )

        helpers.update_animeepisode_references([new_episode], self.user)

        self.assertEqual(new_episode.related_season.id, season.id)

    def test_bulk_create_media_links_fresh_anime_episode_to_fresh_season(self):
        """A brand-new series+season+episode created in one run must not crash.

        bulk_create_with_history only reports new primary keys back onto the
        original (still-unsaved) instances on Postgres - on other backends it
        returns a separately-fetched list instead. Without patching pks back
        onto the originals, AnimeEpisode's bulk_create sees its
        related_season still has no pk and Django refuses to save it.
        """
        series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
        )
        series = AnimeSeries(item=series_item, user=self.user)

        season_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=1,
        )
        season = AnimeSeason(item=season_item, user=self.user, related_series=series)

        episode_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="My Hero Academia",
            season_number=1,
            episode_number=1,
        )
        episode = AnimeEpisode(item=episode_item, related_season=season)

        helpers.bulk_create_media(
            {
                MediaTypes.ANIME_SERIES.value: [series],
                MediaTypes.ANIME_SEASON.value: [season],
                MediaTypes.ANIME_EPISODE.value: [episode],
            },
            self.user,
        )

        saved_episode = AnimeEpisode.objects.get(item=episode_item)
        self.assertEqual(saved_episode.related_season.item.id, season_item.id)

    def test_bulk_create_media_links_fresh_episode_to_fresh_season(self):
        """The TV equivalent of the same fresh-chain bulk_create scenario."""
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test Show",
        )
        tv = TV(item=tv_item, user=self.user)

        season_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test Show",
            season_number=1,
        )
        season = Season(item=season_item, user=self.user, related_tv=tv)

        episode_item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test Show",
            season_number=1,
            episode_number=1,
        )
        episode = Episode(item=episode_item, related_season=season)

        helpers.bulk_create_media(
            {
                MediaTypes.TV.value: [tv],
                MediaTypes.SEASON.value: [season],
                MediaTypes.EPISODE.value: [episode],
            },
            self.user,
        )

        saved_episode = Episode.objects.get(item=episode_item)
        self.assertEqual(saved_episode.related_season.item.id, season_item.id)

    def test_bulk_create_media_ignores_dict_key_insertion_order(self):
        """bulk_create_media must not depend on bulk_media_list's key order.

        A real import builds this dict incrementally: a show whose season
        already exists in the DB never touches bulk_media[ANIME_SEASON] (only
        bulk_media[ANIME_EPISODE] for its new episodes), so ANIME_EPISODE's
        key can end up inserted before ANIME_SEASON's. If a later, brand-new
        show then needs a fresh season, naively iterating dict order would
        bulk_create episodes before their own season exists.
        """
        series_item = Item.objects.create(
            media_id="81472",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Dragon Ball Z",
        )
        series = AnimeSeries(item=series_item, user=self.user)

        season_item = Item.objects.create(
            media_id="81472",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Dragon Ball Z",
            season_number=1,
        )
        season = AnimeSeason(item=season_item, user=self.user, related_series=series)

        episode_item = Item.objects.create(
            media_id="81472",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Dragon Ball Z",
            season_number=1,
            episode_number=1,
        )
        episode = AnimeEpisode(item=episode_item, related_season=season)

        # Episode key inserted first - the order a real run can produce, and
        # the opposite of what these models actually depend on.
        helpers.bulk_create_media(
            {
                MediaTypes.ANIME_EPISODE.value: [episode],
                MediaTypes.ANIME_SERIES.value: [series],
                MediaTypes.ANIME_SEASON.value: [season],
            },
            self.user,
        )

        saved_episode = AnimeEpisode.objects.get(item=episode_item)
        self.assertEqual(saved_episode.related_season.item.id, season_item.id)

    def test_bulk_create_media_still_raises_for_a_truly_unsaved_relation(self):
        """The diagnostic wrapper must not swallow a genuine unsaved-FK error."""
        season_item = Item.objects.create(
            media_id="999999",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Ghost",
            season_number=1,
        )
        # Never saved, never included in the batch - update_animeepisode_
        # references can't find it, simulating a genuine unsaved relation.
        ghost_season = AnimeSeason(item=season_item, user=self.user)

        episode_item = Item.objects.create(
            media_id="999999",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Ghost",
            season_number=1,
            episode_number=1,
        )
        episode = AnimeEpisode(item=episode_item, related_season=ghost_season)

        with self.assertRaises(ValueError):
            helpers.bulk_create_media(
                {MediaTypes.ANIME_EPISODE.value: [episode]},
                self.user,
            )

    @patch("django.contrib.messages.error")
    def test_create_import_schedule(self, mock_messages):
        """Test creating import schedule."""
        request = Mock()
        request.user = self.user

        helpers.create_import_schedule(
            "testuser",
            request,
            "new",
            "daily",
            "14:30",
            source="TestSource",
        )

        schedule = PeriodicTask.objects.first()
        self.assertIsNotNone(schedule)
        self.assertEqual(
            schedule.name,
            "Import from TestSource for testuser at 14:30:00 daily",
        )

        helpers.create_import_schedule(
            "testuser",
            request,
            "new",
            "daily",
            "14:30",
            source="TestSource",
        )
        mock_messages.assert_called_with(
            request,
            "The same import task is already scheduled.",
        )

    @patch("django.contrib.messages.error")
    def test_create_import_schedule_invalid_time(self, mock_messages):
        """Test creating import schedule with invalid time."""
        request = Mock()
        request.user = self.user

        helpers.create_import_schedule(
            "testuser",
            request,
            "new",
            "daily",
            "25:00",  # Invalid time
            source="TestSource",
        )

        mock_messages.assert_called_with(request, "Invalid import time.")
        self.assertEqual(PeriodicTask.objects.count(), 0)

    def test_create_import_schedule_every_2_days(self):
        """Test creating import schedule for every 2 days."""
        request = Mock()
        request.user = self.user

        helpers.create_import_schedule(
            "testuser",
            request,
            "new",
            "every_2_days",
            "14:30",
            source="TestSource",
        )

        schedule = CrontabSchedule.objects.first()
        self.assertEqual(schedule.day_of_week, "*/2")

    def test_get_existing_media_skips_media_types_without_a_model(self):
        """get_existing_media tolerates MediaTypes with no model registered.

        Also confirms SEASON/EPISODE are excluded by name (sub-browsable, not
        a top-level import target) and the anime types resolve without
        raising even with no data for this user.
        """
        existing = helpers.get_existing_media(self.user)

        self.assertNotIn(MediaTypes.ANIME_SERIES.value, existing)
        self.assertNotIn(MediaTypes.ANIME_SEASON.value, existing)
        self.assertNotIn(MediaTypes.ANIME_EPISODE.value, existing)
        self.assertNotIn(MediaTypes.SEASON.value, existing)
        self.assertNotIn(MediaTypes.EPISODE.value, existing)

    def test_backdate_media_instance_sets_progressed_at_for_flat_media_type(self):
        """Test a flat media type's progressed_at gets backdated.

        A media type with no episode-level breakdown (e.g. movie) must
        have its live progressed_at backdated, or it silently falls back
        to MonitorField's own default of "now" at construction time.
        """
        history_date = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
        )
        movie = Movie(item=item, user=self.user, progress=1)

        helpers.backdate_media_instance(movie, MediaTypes.MOVIE.value, history_date)

        self.assertEqual(movie._history_date, history_date)
        self.assertEqual(movie.progressed_at, history_date)

    def test_backdate_media_instance_skips_progressed_at_for_computed_media_type(self):
        """Test a Season's computed progressed_at is left alone.

        Season (and TV/AnimeSeries/AnimeSeason) compute progressed_at from
        their episodes' real end_date, as a read-only property that
        shadows the underlying stored field - it must never be assigned
        directly.
        """
        history_date = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Test Season",
        )
        season = Season(item=item, user=self.user)

        helpers.backdate_media_instance(season, MediaTypes.SEASON.value, history_date)

        self.assertEqual(season._history_date, history_date)

    def test_backdate_media_instance_skips_progressed_at_for_episode(self):
        """Test Episode only gets the historical audit-trail date set.

        Episode has no progressed_at field at all - only the historical
        audit-trail date should be set.
        """
        history_date = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        season_item = Item.objects.create(
            media_id="2",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Test Season",
        )
        # status=Planning avoids the completion-tracking save() path, which
        # fetches season metadata - matches test_update_episode_references above.
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id="2",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Test Episode",
        )
        episode = Episode(item=episode_item, related_season=season)

        helpers.backdate_media_instance(episode, MediaTypes.EPISODE.value, history_date)

        self.assertEqual(episode._history_date, history_date)
