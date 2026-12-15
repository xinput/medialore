"""Tests for the item facts backfill."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from app import item_facts, tasks
from app.item_facts import backfill_batch, items_needing_facts
from app.models import (
    TV,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)

GET_METADATA = "app.providers.services.get_media_metadata"


class BackfillTests(TestCase):
    """Test items_needing_facts and backfill_batch."""

    def setUp(self):
        """Create a user and silence release fetching."""
        patcher = patch("app.models.Item.fetch_releases")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = get_user_model().objects.create_user(
            username="u",
            password="p",  # noqa: S106
        )

    def _movie(self, media_id, **kwargs):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="x",
            **kwargs,
        )
        Movie.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
        return item

    def test_selects_unchecked_and_stale_runtime(self):
        """Unchecked and stale null-runtime items are selected."""
        now = timezone.now()
        unchecked = self._movie("1")
        stale_movie = self._movie("2", facts_checked_at=now - timedelta(days=8))
        self._movie("3", facts_checked_at=now - timedelta(days=2))
        game = Item.objects.create(
            media_id="4",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="G",
            image="x",
            facts_checked_at=now - timedelta(days=8),
        )
        Game.objects.create(item=game, user=self.user, status=Status.PLANNING.value)
        Item.objects.create(
            media_id="5",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Unreferenced",
            image="x",
        )
        self.assertCountEqual(
            items_needing_facts(now),
            [unchecked, stale_movie],
        )

    def test_old_releases_without_runtime_are_not_retried(self):
        """A null runtime is retried only for releases from last year on."""
        now = timezone.now()
        stale = now - timedelta(days=8)
        old = self._movie("1", facts_checked_at=stale, release_year=now.year - 2)
        recent = self._movie("2", facts_checked_at=stale, release_year=now.year - 1)
        undated = self._movie("3", facts_checked_at=stale)

        self.assertCountEqual(items_needing_facts(now), [recent, undated])
        self.assertNotIn(old, items_needing_facts(now))

    def test_manual_items_marked_checked_not_fetched(self):
        """Manual items are never fetched but get stamped."""
        item = Item.objects.create(
            media_id="m1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Mine",
            image="x",
        )
        Movie.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
        with patch(GET_METADATA) as mock:
            processed = backfill_batch(pause=0)
        mock.assert_not_called()
        self.assertEqual(processed, 0)
        item.refresh_from_db()
        self.assertIsNotNone(item.facts_checked_at)

    @patch(GET_METADATA)
    def test_season_fetched_once_for_its_episodes(self, mock_metadata):
        """Episodes of one season share a single provider call."""
        season_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="BB",
            image="x",
            season_number=1,
            facts_checked_at=timezone.now(),
        )
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="BB",
            image="x",
            facts_checked_at=timezone.now(),
        )
        tv = TV.objects.bulk_create(
            [TV(item=tv_item, user=self.user, status=Status.PLANNING.value)],
        )[0]
        # bulk_create skips Season.save, which would fetch the parent show.
        season = Season.objects.bulk_create(
            [
                Season(
                    related_tv=tv,
                    item=season_item,
                    user=self.user,
                    status=Status.PLANNING.value,
                ),
            ],
        )[0]
        episodes = []
        for number in (1, 2, 3):
            item = Item.objects.create(
                media_id="1396",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="BB",
                image="x",
                season_number=1,
                episode_number=number,
            )
            Episode.objects.bulk_create([Episode(item=item, related_season=season)])
            episodes.append(item)
        mock_metadata.return_value = {
            "season/1": {
                "genres": [{"name": "Drama"}],
                "episodes": [
                    {"episode_number": n, "runtime": 40 + n, "air_date": "2008-01-20"}
                    for n in (1, 2, 3)
                ],
            },
        }
        self.assertEqual(backfill_batch(pause=0), 3)
        mock_metadata.assert_called_once_with("tv_with_seasons", "1396", "tmdb", [1])
        for number, item in zip((1, 2, 3), episodes, strict=True):
            item.refresh_from_db()
            self.assertEqual(item.runtime_minutes, 40 + number)
            self.assertEqual(item.release_year, 2008)
            self.assertEqual(item.genres, ["Drama"])
            self.assertIsNotNone(item.facts_checked_at)

    @patch(GET_METADATA)
    def test_provider_error_marks_checked(self, mock_metadata):
        """A failing item is stamped and the batch moves on."""
        first = self._movie("10")
        second = self._movie("11")
        mock_metadata.side_effect = [
            RuntimeError("boom"),
            {"details": {"runtime": 100, "release_date": "2000-01-01"}},
        ]
        self.assertEqual(backfill_batch(pause=0), 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNotNone(first.facts_checked_at)
        self.assertIsNone(first.runtime_minutes)
        self.assertEqual(second.runtime_minutes, 100)

    @patch(GET_METADATA, return_value={"details": {"runtime": 90}})
    def test_limit_respected(self, _mock):
        """Only ``limit`` items are processed per batch."""
        for number in range(60):
            self._movie(str(number))
        self.assertEqual(backfill_batch(limit=50, pause=0), 50)
        self.assertEqual(items_needing_facts(timezone.now()).count(), 10)

    def test_beat_entry_exists(self):
        """The beat schedule runs the backfill every 15 minutes."""
        entry = settings.CELERY_BEAT_SCHEDULE["backfill_item_facts"]
        self.assertEqual(entry["task"], "Backfill item facts")
        self.assertEqual(entry["schedule"], 900)

    @patch(GET_METADATA, return_value={"details": {"runtime": 90}})
    def test_command_respects_limit(self, _mock):
        """The command stops after --limit items."""
        for number in range(5):
            self._movie(str(number))
        call_command("backfill_item_facts", limit=3, stdout=StringIO())
        self.assertEqual(items_needing_facts(timezone.now()).count(), 2)
        call_command("backfill_item_facts", stdout=StringIO())
        self.assertEqual(items_needing_facts(timezone.now()).count(), 0)

    def _anime_season(self):
        series_item = Item.objects.create(
            media_id="777",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="A",
            image="x",
            facts_checked_at=timezone.now(),
        )
        series = AnimeSeries.objects.bulk_create(
            [
                AnimeSeries(
                    item=series_item, user=self.user, status=Status.PLANNING.value
                )
            ],
        )[0]
        season_item = Item.objects.create(
            media_id="777",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="A",
            image="x",
            season_number=1,
            facts_checked_at=timezone.now(),
        )
        return AnimeSeason.objects.bulk_create(
            [
                AnimeSeason(
                    related_series=series,
                    item=season_item,
                    user=self.user,
                    status=Status.PLANNING.value,
                ),
            ],
        )[0]

    @patch(GET_METADATA)
    def test_anime_episodes_use_anime_series_call(self, mock_metadata):
        """Anime episode items are filled via anime_series_with_seasons."""
        season = self._anime_season()
        items = []
        for number in (1, 2):
            item = Item.objects.create(
                media_id="777",
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_EPISODE.value,
                title="A",
                image="x",
                season_number=1,
                episode_number=number,
            )
            AnimeEpisode.objects.bulk_create(
                [AnimeEpisode(item=item, related_season=season)],
            )
            items.append(item)
        mock_metadata.return_value = {
            "season/1": {
                "genres": [{"name": "Action"}],
                "episodes": [
                    {"episode_number": n, "runtime": 20 + n, "air_date": "2019-04-06"}
                    for n in (1, 2)
                ],
            },
        }
        self.assertEqual(backfill_batch(pause=0), 2)
        mock_metadata.assert_called_once_with(
            "anime_series_with_seasons",
            "777",
            "tvdb",
            [1],
        )
        for number, item in zip((1, 2), items, strict=True):
            item.refresh_from_db()
            self.assertEqual(item.runtime_minutes, 20 + number)
            self.assertEqual(item.genres, ["Action"])

    @patch("app.tasks.backfill_batch", return_value=7)
    def test_task_calls_backfill_batch(self, mock_batch):
        """The celery task runs one batch and returns its count."""
        self.assertEqual(tasks.backfill_item_facts(), 7)
        mock_batch.assert_called_once_with()

    @patch(GET_METADATA, return_value={"details": {"runtime": 95}})
    def test_stale_item_reprocessed_gets_fresh_stamp(self, _mock):
        """A stale null-runtime movie is refetched and restamped."""
        old = timezone.now() - timedelta(days=8)
        item = self._movie("20", facts_checked_at=old)
        self.assertEqual(backfill_batch(pause=0), 1)
        item.refresh_from_db()
        self.assertEqual(item.runtime_minutes, 95)
        self.assertGreater(item.facts_checked_at, old + timedelta(days=7))

    @patch(GET_METADATA, return_value={"details": {"runtime": 95}})
    def test_apply_failure_stamps_and_continues(self, _mock):
        """A failure while storing one item does not block the next."""
        first = self._movie("30")
        second = self._movie("31")
        real_apply = item_facts.apply_facts

        def flaky(item, *args, **kwargs):
            if item.pk == first.pk:
                msg = "db broke"
                raise RuntimeError(msg)
            return real_apply(item, *args, **kwargs)

        with patch("app.item_facts.apply_facts", side_effect=flaky):
            self.assertEqual(backfill_batch(pause=0), 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNotNone(first.facts_checked_at)
        self.assertIsNone(first.runtime_minutes)
        self.assertEqual(second.runtime_minutes, 95)
