import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import Episode, MediaTypes, Movie, Status
from events.models import NowPlaying


def movie_payload(event="stop", **overrides):
    """Return a Silo movie event, with fields replaced by overrides."""
    payload = {
        "event_id": f"movie-{event}",
        "event": event,
        "completed": event == "stop",
        "position_seconds": 600,
        "duration_seconds": 6000,
        "media": {
            "type": "movie",
            "title": "The Matrix",
            "year": 1999,
            "ids": {"tmdb": "603"},
        },
    }
    payload.update(overrides)
    return payload


def episode_payload(event="stop", **overrides):
    """Return a Silo episode event, with fields replaced by overrides."""
    payload = {
        "event_id": f"episode-{event}",
        "event": event,
        "completed": event == "stop",
        "media": {
            "type": "episode",
            "title": "The One Where Monica Gets a Roommate",
            "ids": {"tvdb": "303821", "imdb": "tt0583459"},
            "series": {"title": "Friends", "ids": {"tvdb": "79168", "tmdb": "1668"}},
            "season": 1,
            "episode": 1,
        },
    }
    payload.update(overrides)
    return payload


class SiloWebhookTests(TestCase):
    """Tests for the Silo plugin webhook."""

    def setUp(self):
        """Create a user with a webhook token."""
        self.client = Client()
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("silo_webhook", kwargs={"token": "test-token"})

    def post(self, payload, url=None):
        """Post a payload as JSON."""
        return self.client.post(
            url or self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

    @override_settings(VERSION="9.9.9")
    def test_get_checks_token_and_names_account(self):
        """GET with a valid token returns the username and version."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"username": "testuser", "version": "9.9.9"})

    def test_invalid_token(self):
        """An unknown token is refused for GET and POST."""
        url = reverse("silo_webhook", kwargs={"token": "wrong"})
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.post(movie_payload(), url).status_code, 401)

    def test_invalid_payloads_answer_400(self):
        """Payloads that are not valid Silo events answer 400 with a reason."""
        cases = [
            "not json",
            [1, 2],
            {**movie_payload(), "event_id": ""},
            {**movie_payload(), "event": "scrobble"},
            {**movie_payload(), "media": {"type": "book", "ids": {}}},
            {**movie_payload(), "occurred_at": "yesterday"},
            {**movie_payload(), "occurred_at": "2026-12-30T10:00:00"},
            episode_payload(media={"type": "episode", "ids": {"tvdb": "1"}}),
        ]
        for payload in cases:
            body = payload if isinstance(payload, str) else json.dumps(payload)
            response = self.client.post(
                self.url,
                data=body,
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 400, payload)
            self.assertIn("error", response.json())

    def test_completed_stop_logs_movie_at_occurred_at(self):
        """A finished stop completes the movie, dated by occurred_at."""
        occurred = datetime(2026, 12, 29, 21, 14, 37, tzinfo=UTC)
        response = self.post(movie_payload(occurred_at=occurred.isoformat()))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "applied"})
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.end_date, occurred.replace(second=0))

    def test_repeated_event_is_ignored(self):
        """An event id seen before is not applied again."""
        payload = movie_payload()
        self.assertEqual(self.post(payload).json(), {"status": "applied"})
        with patch("integrations.webhooks.silo.cache.add", return_value=False):
            response = self.post(payload)
        self.assertEqual(response.json(), {"status": "duplicate"})
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_failed_event_can_be_retried(self):
        """An event that failed is applied when Silo retries it."""
        payload = movie_payload()
        with (
            patch(
                "integrations.webhooks.silo.SiloWebhookProcessor._process_media",
                side_effect=RuntimeError("TMDB down"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self.post(payload)
        self.assertEqual(self.post(payload).json(), {"status": "applied"})

    def test_future_occurred_at_is_clamped_to_now(self):
        """A watch is never dated in the future."""
        future = timezone.now() + timedelta(days=2)
        self.post(movie_payload(occurred_at=future.isoformat()))
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertLessEqual(movie.end_date, timezone.now())

    def test_unfinished_stop_leaves_movie_in_progress(self):
        """An unfinished stop marks the movie in progress."""
        self.post(movie_payload(completed=False))
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)

    @patch("integrations.webhooks.silo.SiloWebhookProcessor._process_media")
    def test_start_shows_now_playing_and_stop_clears_it(self, mock_process):
        """Start and pause drive the banner, stop clears it."""
        self.post(movie_payload("start", device="Living Room TV"))
        row = NowPlaying.objects.get(user=self.user)
        self.assertEqual(row.title, "The Matrix")
        self.assertAlmostEqual(row.progress, 0.1)
        self.assertEqual(row.state, NowPlaying.State.PLAYING)
        self.assertEqual(row.device, "Living Room TV (Silo)")

        self.post(movie_payload("pause"))
        self.assertEqual(
            NowPlaying.objects.get(user=self.user).state,
            NowPlaying.State.PAUSED,
        )

        self.post(movie_payload("stop", completed=False))
        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())
        # start and stop touch the history, pause does not
        self.assertEqual(mock_process.call_count, 2)

    @patch("integrations.webhooks.silo.SiloWebhookProcessor._process_media")
    def test_late_start_does_not_touch_now_playing(self, _mock_process):
        """A start delivered late leaves the banner alone."""
        late = timezone.now() - timedelta(hours=1)
        self.post(movie_payload("start", occurred_at=late.isoformat()))
        self.assertFalse(NowPlaying.objects.filter(user=self.user).exists())

    @patch("integrations.webhooks.silo.SiloWebhookProcessor._process_media")
    def test_episode_now_playing_uses_series_title(self, _mock_process):
        """An episode banner shows the series and episode number."""
        self.post(episode_payload("start"))
        row = NowPlaying.objects.get(user=self.user)
        self.assertEqual(row.media_type, MediaTypes.TV.value)
        self.assertEqual(row.title, "Friends")
        self.assertEqual(row.subtitle, "S01E01")

    def test_completed_stop_logs_episode(self):
        """A finished episode stop logs the episode, dated by occurred_at."""
        occurred = datetime(2026, 12, 29, 20, 0, tzinfo=UTC)
        response = self.post(episode_payload(occurred_at=occurred.isoformat()))

        self.assertEqual(response.status_code, 200)
        episode = Episode.objects.get(related_season__user=self.user)
        self.assertEqual(episode.item.media_id, "1668")
        self.assertEqual(episode.item.season_number, 1)
        self.assertEqual(episode.item.episode_number, 1)
        self.assertEqual(episode.end_date, occurred)

    @patch("integrations.webhooks.silo.SiloWebhookProcessor._process_media")
    def test_media_without_ids_is_accepted_but_not_tracked(self, mock_process):
        """Media without ids is acknowledged without tracking."""
        payload = movie_payload(media={"type": "movie", "title": "Home Video"})
        self.assertEqual(self.post(payload).status_code, 200)
        mock_process.assert_not_called()
