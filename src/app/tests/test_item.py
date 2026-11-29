from unittest.mock import patch

from django.db import IntegrityError
from django.test import TestCase

from app.models import Item, MediaTypes, Sources


class ItemConstraintTests(TestCase):
    """Test Item's season/episode CheckConstraints for the new anime media types."""

    def test_anime_season_requires_season_number(self):
        """Test anime_season Item without season_number violates the constraint."""
        with self.assertRaises(IntegrityError):
            Item.objects.create(
                media_id="1",
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SEASON.value,
                title="Test",
                image="http://example.com/image.jpg",
            )

    def test_anime_episode_requires_season_and_episode_number(self):
        """Test anime_episode Item without both numbers violates the constraint."""
        with self.assertRaises(IntegrityError):
            Item.objects.create(
                media_id="1",
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_EPISODE.value,
                title="Test",
                image="http://example.com/image.jpg",
                season_number=1,
            )

    def test_anime_series_rejects_season_number(self):
        """Test anime_series Item with a season_number violates the constraint."""
        with self.assertRaises(IntegrityError):
            Item.objects.create(
                media_id="1",
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SERIES.value,
                title="Test",
                image="http://example.com/image.jpg",
                season_number=1,
            )

    def test_anime_season_and_episode_item_valid(self):
        """Test a correctly-formed anime_season/anime_episode Item saves."""
        season_item = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Test",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.assertIsNotNone(season_item.pk)

        episode_item = Item.objects.create(
            media_id="1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Test",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        self.assertIsNotNone(episode_item.pk)


class ItemFetchReleasesTests(TestCase):
    """Test Item.fetch_releases's season-to-parent redirect behavior."""

    @patch("app.models.events.tasks.reload_calendar")
    def test_fetch_releases_redirects_season_to_tv(self, mock_reload_calendar):
        """A SEASON item should redirect to its existing parent TV item."""
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="http://example.com/image.jpg",
        )
        season_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Breaking Bad",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        season_item.fetch_releases(delay=False)

        mock_reload_calendar.assert_called_once_with(item_ids=[tv_item.id])

    @patch("app.models.providers.services.get_media_metadata")
    @patch("app.models.events.tasks.reload_calendar")
    def test_fetch_releases_redirects_anime_season_to_anime_series(
        self,
        mock_reload_calendar,
        mock_get_media_metadata,
    ):
        """An ANIME_SEASON item should redirect to its parent ANIME_SERIES item."""
        series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
        )
        season_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        season_item.fetch_releases(delay=False)

        mock_get_media_metadata.assert_not_called()
        mock_reload_calendar.assert_called_once_with(item_ids=[series_item.id])

    @patch("app.models.providers.services.get_media_metadata")
    @patch("app.models.events.tasks.reload_calendar")
    def test_fetch_releases_creates_anime_series_when_missing(
        self,
        mock_reload_calendar,
        mock_get_media_metadata,
    ):
        """An ANIME_SEASON item should create its parent ANIME_SERIES if missing."""
        mock_get_media_metadata.return_value = {
            "title": "My Hero Academia",
            "image": "http://example.com/series.jpg",
        }
        season_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        season_item.fetch_releases(delay=False)

        created_series = Item.objects.get(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
        )
        self.assertEqual(created_series.title, "My Hero Academia")
        mock_reload_calendar.assert_called_once_with(
            item_ids=[created_series.id],
        )


class ItemFetchReleasesDelayTests(TestCase):
    """A delayed calendar reload is queued only once the transaction commits."""

    def setUp(self):
        """Create a TV item."""
        self.item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="http://example.com/image.jpg",
        )

    @patch("app.models.events.tasks.reload_calendar.delay")
    def test_delay_waits_for_commit(self, mock_delay):
        """Nothing is queued inside the transaction; the commit queues it."""
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.item.fetch_releases(delay=True)

        mock_delay.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        mock_delay.assert_called_once_with(item_ids=[self.item.id])

    @patch("app.models.events.tasks.reload_calendar.delay")
    def test_delay_runs_on_commit(self, mock_delay):
        """Committing runs the queued reload for the item."""
        with self.captureOnCommitCallbacks(execute=True):
            self.item.fetch_releases(delay=True)

        mock_delay.assert_called_once_with(item_ids=[self.item.id])
