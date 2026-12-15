"""Tests for the item facts backfill."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from app.item_facts import backfill_batch, items_needing_facts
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
