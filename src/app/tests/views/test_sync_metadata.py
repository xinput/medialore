from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Sources
from app.providers import tvdb


class SyncMetadataViewTests(TestCase):
    """Test the sync_metadata view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    @patch("app.providers.tvdb.process_episodes")
    @patch("app.providers.services.get_media_metadata")
    def test_sync_anime_season_refreshes_episode_items(
        self,
        mock_get_metadata,
        mock_process_episodes,
    ):
        """Test syncing an AnimeSeason refreshes its tracked episode Items."""
        mock_get_metadata.return_value = {
            "title": "My Hero Academia",
            "image": "http://example.com/season.jpg",
        }
        mock_process_episodes.return_value = [
            {"episode_number": 1, "image": "http://example.com/new-ep1.jpg"},
        ]
        episode_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Old Title",
            image="http://example.com/old-ep1.jpg",
            season_number=1,
            episode_number=1,
        )

        self.client.post(
            reverse(
                "sync_metadata",
                kwargs={
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.ANIME_SEASON.value,
                    "media_id": "305074",
                    "season_number": 1,
                },
            ),
        )

        episode_item.refresh_from_db()
        self.assertEqual(episode_item.title, "My Hero Academia")
        self.assertEqual(episode_item.image, "http://example.com/new-ep1.jpg")

    @patch("app.providers.tvdb.process_episodes", return_value=[])
    @patch("app.providers.services.get_media_metadata")
    def test_sync_tvdb_anime_clears_series_cache(
        self,
        mock_get_metadata,
        _mock_process_episodes,
    ):
        """Test syncing a TVDB anime series or season drops the cached series data.

        Season data is built from the cached series() response, so a sync that
        only drops a season-level key never fetched new artwork from TVDB.
        """
        mock_get_metadata.return_value = {
            "title": "Fool Night",
            "image": "http://example.com/poster.jpg",
        }
        series_key = tvdb.series_cache_key(479566)
        episodes_key = "tvdb_series_episodes_479566"

        for media_type, season_number in (
            (MediaTypes.ANIME_SEASON.value, 1),
            (MediaTypes.ANIME_SERIES.value, None),
        ):
            with self.subTest(media_type=media_type):
                cache.set(series_key, {"stale": True})
                cache.set(episodes_key, [])
                kwargs = {
                    "source": Sources.TVDB.value,
                    "media_type": media_type,
                    "media_id": "479566",
                }
                if season_number is not None:
                    kwargs["season_number"] = season_number

                self.client.post(reverse("sync_metadata", kwargs=kwargs))

                self.assertIsNone(cache.get(series_key))
                self.assertIsNone(cache.get(episodes_key))
