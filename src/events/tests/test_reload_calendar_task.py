from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import Item, MediaTypes, Sources
from events import tasks


class ReloadCalendarTaskTests(TestCase):
    """reload_calendar takes ids (JSON-safe) and loads the objects itself."""

    def setUp(self):
        """Create a user and a TV item."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="http://example.com/image.jpg",
        )

    @patch("events.tasks.fetch_releases", return_value="ok")
    def test_user_id_is_resolved_to_user(self, mock_fetch):
        """user_id loads the user."""
        tasks.reload_calendar(user_id=self.user.id)

        mock_fetch.assert_called_once_with(user=self.user, items_to_process=None)

    @patch("events.tasks.fetch_releases", return_value="ok")
    def test_item_ids_are_resolved_to_items(self, mock_fetch):
        """item_ids loads the items."""
        tasks.reload_calendar(item_ids=[self.item.id])

        mock_fetch.assert_called_once_with(user=None, items_to_process=[self.item])

    @patch("events.tasks.fetch_releases", return_value="ok")
    def test_no_arguments_reloads_everything(self, mock_fetch):
        """No arguments reloads the calendar for everyone."""
        tasks.reload_calendar()

        mock_fetch.assert_called_once_with(user=None, items_to_process=None)

    @patch("events.tasks.fetch_releases", return_value="ok")
    def test_missing_item_ids_do_not_reload_everything(self, mock_fetch):
        """Ids whose items are gone skip the reload instead of reloading all."""
        with self.assertLogs("events.tasks", level="INFO") as logs:
            result = tasks.reload_calendar(item_ids=[self.item.id + 1000])

        mock_fetch.assert_not_called()
        self.assertEqual(result, "No items to process")
        self.assertIn("No items found", "\n".join(logs.output))
