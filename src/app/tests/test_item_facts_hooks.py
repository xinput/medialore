"""Tests for filling item facts where metadata is already in hand."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.item_facts import apply_facts
from app.metadata_sync import sync_item, upsert_item
from app.models import Item, MediaTypes, Sources

MOVIE_METADATA = {
    "title": "Twister",
    "image": "http://example.com/twister.jpg",
    "details": {"release_date": "1996-05-10", "runtime": "1h 25m"},
    "genres": [{"name": "Action"}, {"name": "Adventure"}],
}


class ApplyFactsTests(TestCase):
    """Test apply_facts."""

    def _item(self, **kwargs):
        return Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="T",
            image="x",
            **kwargs,
        )

    def test_upsert_item_fills_facts(self):
        """upsert_item stores runtime, year and genres."""
        metadata = {
            **MOVIE_METADATA,
            "details": {"release_date": "1996-05-10", "runtime": 145},
        }
        item = upsert_item(
            metadata,
            media_id="664",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
        )
        item.refresh_from_db()
        self.assertEqual(item.runtime_minutes, 145)
        self.assertEqual(item.release_year, 1996)
        self.assertEqual(item.genres, ["Action", "Adventure"])
        self.assertIsNotNone(item.facts_checked_at)

    def test_empty_metadata_keeps_existing_facts(self):
        """Empty metadata never wipes known facts."""
        item = self._item(runtime_minutes=145, release_year=1996, genres=["Drama"])
        apply_facts(item, MediaTypes.MOVIE.value, {})
        item.refresh_from_db()
        self.assertEqual(item.runtime_minutes, 145)
        self.assertEqual(item.release_year, 1996)
        self.assertEqual(item.genres, ["Drama"])
        self.assertIsNotNone(item.facts_checked_at)

    def test_new_values_overwrite(self):
        """New non-empty values replace old ones."""
        item = self._item(runtime_minutes=100)
        apply_facts(
            item,
            MediaTypes.MOVIE.value,
            {"details": {"runtime": 120}, "genres": ["Comedy"]},
        )
        item.refresh_from_db()
        self.assertEqual(item.runtime_minutes, 120)
        self.assertEqual(item.genres, ["Comedy"])

    def test_save_false_does_not_persist(self):
        """save=False only mutates the instance."""
        item = self._item()
        apply_facts(item, MediaTypes.MOVIE.value, MOVIE_METADATA, save=False)
        self.assertEqual(item.release_year, 1996)
        item.refresh_from_db()
        self.assertIsNone(item.release_year)
        self.assertIsNone(item.facts_checked_at)


class SyncSeasonFactsTests(TestCase):
    """Test sync_item fills episode facts from season metadata."""

    def setUp(self):
        """Clear the cache."""
        cache.clear()

    @patch("app.metadata_sync.Item.fetch_releases")
    @patch("app.providers.services.get_media_metadata")
    def test_sync_season_fills_episode_runtime(self, mock_metadata, _fetch):
        """Season sync fills stored episode facts."""
        mock_metadata.return_value = {
            "media_id": "1396",
            "season_number": 1,
            "title": "Breaking Bad",
            "image": "http://example.com/s1.jpg",
            "genres": [{"name": "Drama"}],
            "episodes": [
                {
                    "episode_number": 1,
                    "air_date": "2008-01-20",
                    "still_path": None,
                    "name": "Pilot",
                    "overview": "",
                    "runtime": 58,
                },
                {
                    "episode_number": 2,
                    "air_date": "2008-01-27",
                    "still_path": None,
                    "name": "Cat",
                    "overview": "",
                    "runtime": 48,
                },
            ],
        }
        items = {
            n: Item.objects.create(
                media_id="1396",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="old",
                image="x",
                season_number=1,
                episode_number=n,
            )
            for n in (1, 2)
        }
        sync_item(Sources.TMDB.value, MediaTypes.SEASON.value, "1396", 1)
        for n, runtime in ((1, 58), (2, 48)):
            items[n].refresh_from_db()
            self.assertEqual(items[n].runtime_minutes, runtime)
            self.assertEqual(items[n].release_year, 2008)
            self.assertEqual(items[n].genres, ["Drama"])
            self.assertIsNotNone(items[n].facts_checked_at)
