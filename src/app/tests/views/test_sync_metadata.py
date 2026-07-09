from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Sources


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
