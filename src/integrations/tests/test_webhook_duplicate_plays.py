"""Tests for skipping repeated "played" webhooks.

Media servers can send the same "played" event several times within a few
seconds (for example Jellyfin's MarkPlayed followed by Stop). Those must be
recorded as one play.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from app.models import Episode, Movie, Status
from integrations.webhooks.jellyfin import JellyfinWebhookProcessor

PLAYED = {"Event": "Stop", "Item": {"UserData": {"Played": True}}}

TV_METADATA = {
    "title": "Test Show",
    "title_en": "",
    "image": "http://example.com/image.jpg",
    "max_progress": 2,
    "details": {"seasons": 1},
    "related": {
        "seasons": [{"season_number": 1, "image": "http://example.com/image.jpg"}],
    },
    "season/1": {
        "image": "http://example.com/image.jpg",
        "episodes": [{"episode_number": 1}, {"episode_number": 2}],
    },
}

MOVIE_METADATA = {
    "title": "Test Movie",
    "title_en": "",
    "image": "http://example.com/image.jpg",
    "max_progress": 1,
    "related": {},
}


class DuplicatePlayTests(TestCase):
    """Repeated "played" webhooks within seconds are one play."""

    def setUp(self):
        """Create a user and a Jellyfin processor."""
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.processor = JellyfinWebhookProcessor()

    @patch("app.providers.tmdb.tv_with_seasons", return_value=TV_METADATA)
    @patch(
        "app.models.providers.services.get_media_metadata",
        return_value=TV_METADATA,
    )
    def test_episode_plays_across_a_minute_boundary_are_one_play(self, *_mocks):
        """12:00:58 and 12:01:01 are three seconds apart, not a minute."""
        first = datetime(2026, 11, 15, 12, 0, 58, tzinfo=UTC)
        second = first + timedelta(seconds=3)

        with patch("django.utils.timezone.now", return_value=first):
            self.processor._handle_tv_episode("126", 1, 1, PLAYED, self.user)
        with patch("django.utils.timezone.now", return_value=second):
            self.processor._handle_tv_episode("126", 1, 1, PLAYED, self.user)

        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            1,
        )

    @patch("app.providers.tmdb.movie", return_value=MOVIE_METADATA)
    @patch(
        "app.providers.services.get_media_metadata",
        return_value=MOVIE_METADATA,
    )
    def test_repeated_movie_play_is_one_watch(self, *_mocks):
        """MarkPlayed then Stop must not record the movie twice."""
        self.processor._handle_movie("603", PLAYED, self.user)
        self.processor._handle_movie("603", PLAYED, self.user)

        movies = Movie.objects.filter(user=self.user)
        self.assertEqual(movies.count(), 1)
        self.assertEqual(movies.get().status, Status.COMPLETED.value)

    @patch("app.providers.tmdb.movie", return_value=MOVIE_METADATA)
    @patch(
        "app.providers.services.get_media_metadata",
        return_value=MOVIE_METADATA,
    )
    def test_movie_rewatch_after_the_window_is_recorded(self, *_mocks):
        """A real rewatch later on is still a second watch."""
        self.processor._handle_movie("603", PLAYED, self.user)
        cache.delete_pattern("webhook_play:*")  # the duplicate window has passed
        self.processor._handle_movie("603", PLAYED, self.user)

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 2)
