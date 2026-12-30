import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    AnimeSeason,
    AnimeSeries,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from events.models import Event


class EventModelTests(TestCase):
    """Test the Event model."""

    def setUp(self):
        """Set up test data."""
        self.credentials = {"username": "testuser", "password": "testpassword"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        # Create test items
        self.season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            season_number=1,
        )

        self.movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
        )

        self.anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Test Anime",
        )

        self.manga_item = Item.objects.create(
            media_id="66296374554",
            source=Sources.MANGAUPDATES.value,
            media_type=MediaTypes.MANGA.value,
            title="Test Manga",
        )

        self.season = Season.objects.create(
            user=self.user,
            item=self.season_item,
            status=Status.IN_PROGRESS.value,
        )

        self.movie = Movie.objects.create(
            user=self.user,
            item=self.movie_item,
            status=Status.PLANNING.value,
        )

        self.anime = Anime.objects.create(
            user=self.user,
            item=self.anime_item,
            status=Status.IN_PROGRESS.value,
        )

        self.manga = Manga.objects.create(
            user=self.user,
            item=self.manga_item,
            status=Status.IN_PROGRESS.value,
        )

        # Create events
        self.now = timezone.now()
        self.tomorrow = self.now + dt.timedelta(days=1)
        self.next_week = self.now + dt.timedelta(days=7)

        self.season_event = Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=self.tomorrow,
        )

        self.movie_event = Event.objects.create(
            item=self.movie_item,
            datetime=self.next_week,
        )

        self.anime_event = Event.objects.create(
            item=self.anime_item,
            content_number=1,
            datetime=self.tomorrow,
        )

        self.manga_event = Event.objects.create(
            item=self.manga_item,
            content_number=1,
            datetime=self.tomorrow,
        )

    def test_event_string_representation(self):
        """Test the string representation of events."""
        # Season event
        self.assertEqual(
            str(self.season_event),
            "Test TV Show S1 E1",
        )

        # Movie event
        self.assertEqual(str(self.movie_event), "Test Movie")

        # Anime event
        self.assertEqual(str(self.anime_event), "Test Anime E1")

        # Manga event
        self.assertEqual(str(self.manga_event), "Test Manga #1")


class EventManagerTests(TestCase):
    """Test the EventManager custom manager."""

    def setUp(self):
        """Set up test data."""
        self.credentials = {"username": "testuser", "password": "testpassword"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        self.credentials_other = {"username": "otheruser", "password": "testpassword"}
        self.other_user = get_user_model().objects.create_user(**self.credentials_other)

        # Create test items
        self.tv_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test TV Show",
        )

        self.season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            season_number=1,
        )

        self.movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
        )

        self.paused_movie_item = Item.objects.create(
            media_id="278",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Paused Movie",
        )

        self.dropped_movie_item = Item.objects.create(
            media_id="424",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Dropped Movie",
        )

        self.manga_item = Item.objects.create(
            media_id="66296374554",
            source=Sources.MANGAUPDATES.value,
            media_type=MediaTypes.MANGA.value,
            title="Test Manga",
        )

        # Create media objects
        self.tv = TV.objects.create(
            user=self.user,
            item=self.tv_item,
            status=Status.IN_PROGRESS.value,
        )

        self.other_tv = TV.objects.create(
            user=self.other_user,
            item=self.tv_item,
            status=Status.IN_PROGRESS.value,
        )

        self.movie = Movie.objects.create(
            user=self.user,
            item=self.movie_item,
            status=Status.PLANNING.value,
        )

        self.paused_movie = Movie.objects.create(
            user=self.user,
            item=self.paused_movie_item,
            status=Status.PAUSED.value,
        )

        self.dropped_movie = Movie.objects.create(
            user=self.user,
            item=self.dropped_movie_item,
            status=Status.DROPPED.value,
        )

        self.manga = Manga.objects.create(
            user=self.user,
            item=self.manga_item,
            status=Status.IN_PROGRESS.value,
        )

        # Use fixed dates instead of timezone.now()
        # Base date: April 15, 2025 at noon UTC
        self.base_date = dt.datetime(2025, 4, 15, 12, 0, 0, tzinfo=dt.UTC)
        self.yesterday = self.base_date - dt.timedelta(days=1)  # April 14
        self.tomorrow = self.base_date + dt.timedelta(days=1)  # April 16
        self.next_week = self.base_date + dt.timedelta(days=7)  # April 22

        # Create events with fixed dates
        self.past_event = Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=self.yesterday,  # April 14
        )

        self.movie_event = Event.objects.create(
            item=self.movie_item,
            datetime=self.next_week,  # April 22
        )

        self.paused_movie_event = Event.objects.create(
            item=self.paused_movie_item,
            datetime=self.next_week,  # April 22
        )

        self.dropped_movie_event = Event.objects.create(
            item=self.dropped_movie_item,
            datetime=self.next_week,  # April 22
        )

        self.season_event = Event.objects.create(
            item=self.season_item,
            content_number=2,
            datetime=self.tomorrow,  # April 16
        )

        # Manga with multiple events
        self.manga_event1 = Event.objects.create(
            item=self.manga_item,
            content_number=1,
            datetime=self.tomorrow,  # April 16
        )

        self.manga_event2 = Event.objects.create(
            item=self.manga_item,
            content_number=2,
            datetime=self.next_week,  # April 22
        )

    def test_get_user_events(self):
        """Test the get_user_events method."""
        # Use fixed dates for testing
        today = self.base_date.date()  # April 15
        next_week = today + dt.timedelta(days=7)  # April 22

        # Get events for the user
        events = Event.objects.get_user_events(self.user, today, next_week)

        # Should include season, movie, and manga events
        self.assertEqual(events.count(), 4)
        self.assertIn(self.season_event, events)
        self.assertIn(self.manga_event1, events)
        self.assertIn(self.movie_event, events)
        self.assertIn(self.manga_event2, events)
        self.assertNotIn(self.past_event, events)

        # Get events for the other user
        other_events = Event.objects.get_user_events(self.other_user, today, next_week)

        # Other user has TV as active, so get season events
        self.assertEqual(other_events.count(), 1)

        # Test with a different date range
        tomorrow = today + dt.timedelta(days=1)  # April 16
        limited_events = Event.objects.get_user_events(self.user, today, tomorrow)

        self.assertEqual(limited_events.count(), 2)
        self.assertIn(self.season_event, limited_events)  # Season event in range
        self.assertIn(self.manga_event1, limited_events)  # Manga event in range
        self.assertNotIn(self.movie_event, limited_events)  # Outside range
        self.assertNotIn(
            self.past_event,
            limited_events,
        )  # Past event, but filtered by active status


class EventManagerAnimeTests(TestCase):
    """Test get_user_events for TVDB-backed anime series/seasons."""

    def setUp(self):
        """Set up an active anime series with two seasons."""
        self.credentials = {"username": "animeuser", "password": "testpassword"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        self.series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
        )
        with patch("app.models.providers.services.get_media_metadata") as mock_metadata:
            mock_metadata.return_value = {"related": {"seasons": []}}
            self.series = AnimeSeries.objects.create(
                item=self.series_item,
                user=self.user,
                status=Status.PAUSED.value,
            )
        AnimeSeries.objects.filter(id=self.series.id).update(
            status=Status.IN_PROGRESS.value,
        )

        self.season_one_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=1,
        )
        self.season_one = AnimeSeason.objects.create(
            item=self.season_one_item,
            user=self.user,
            related_series=self.series,
            status=Status.PLANNING.value,
        )
        # .update() bypasses save(), which would otherwise fire a real
        # get_media_metadata call for the COMPLETED-status branch.
        AnimeSeason.objects.filter(id=self.season_one.id).update(
            status=Status.COMPLETED.value,
        )

        self.season_two_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=2,
        )
        self.season_two = AnimeSeason.objects.create(
            item=self.season_two_item,
            user=self.user,
            related_series=self.series,
            status=Status.IN_PROGRESS.value,
        )

        self.base_date = dt.datetime(2025, 4, 15, 12, 0, 0, tzinfo=dt.UTC)
        self.tomorrow = self.base_date + dt.timedelta(days=1)

        self.season_one_event = Event.objects.create(
            item=self.season_one_item,
            content_number=1,
            datetime=self.tomorrow,
        )
        self.season_two_event = Event.objects.create(
            item=self.season_two_item,
            content_number=1,
            datetime=self.tomorrow,
        )

    def test_get_user_events_includes_anime_season_events(self):
        """Anime season events should appear for an active anime series."""
        today = self.base_date.date()
        next_week = today + dt.timedelta(days=7)

        events = Event.objects.get_user_events(self.user, today, next_week)

        self.assertIn(self.season_one_event, events)
        self.assertIn(self.season_two_event, events)

    def test_get_user_events_excludes_seasons_at_and_after_a_dropped_season(self):
        """Dropping a season should hide its events and later seasons' events."""
        AnimeSeason.objects.filter(id=self.season_two.id).update(
            status=Status.DROPPED.value,
        )

        today = self.base_date.date()
        next_week = today + dt.timedelta(days=7)

        events = Event.objects.get_user_events(self.user, today, next_week)

        self.assertIn(self.season_one_event, events)
        self.assertNotIn(self.season_two_event, events)

    def test_get_user_events_excludes_paused_anime_series(self):
        """A paused anime series should contribute no events at all."""
        AnimeSeries.objects.filter(id=self.series.id).update(
            status=Status.PAUSED.value,
        )

        today = self.base_date.date()
        next_week = today + dt.timedelta(days=7)

        events = Event.objects.get_user_events(self.user, today, next_week)

        self.assertNotIn(self.season_one_event, events)
        self.assertNotIn(self.season_two_event, events)

    def _add_specials_event(self):
        """Track season 0 of the series and give it an upcoming event."""
        specials_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=0,
        )
        return Event.objects.create(
            item=specials_item,
            content_number=1,
            datetime=self.tomorrow,
        )

    def test_get_user_events_includes_specials_by_default(self):
        """Season 0 events appear while hide_specials is off."""
        specials_event = self._add_specials_event()
        today = self.base_date.date()

        events = Event.objects.get_user_events(
            self.user,
            today,
            today + dt.timedelta(days=7),
        )

        self.assertIn(specials_event, events)

    def test_get_user_events_excludes_specials_when_hidden(self):
        """hide_specials drops season 0 events from the calendar."""
        specials_event = self._add_specials_event()
        self.user.hide_specials = True
        self.user.save(update_fields=["hide_specials"])
        today = self.base_date.date()

        events = Event.objects.get_user_events(
            self.user,
            today,
            today + dt.timedelta(days=7),
        )

        self.assertNotIn(specials_event, events)
        self.assertIn(self.season_two_event, events)
