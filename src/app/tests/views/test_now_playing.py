from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import NowPlaying


class NowPlayingViewTests(TestCase):
    """Test the now_playing view and its wiring into the home page."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def test_now_playing_renders_active_row(self):
        """The now_playing endpoint shows title/subtitle when a row exists."""
        NowPlaying.objects.create(
            user=self.user,
            title="Verify Title XYZ",
            subtitle="S01E02",
            image="https://example.com/img.jpg",
            media_type="episode",
            state=NowPlaying.State.PLAYING,
            progress=0.42,
        )

        response = self.client.get(reverse("now_playing"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Verify Title XYZ")

    def test_home_view_includes_now_playing(self):
        """The home page renders now-playing data via the shared context."""
        NowPlaying.objects.create(
            user=self.user,
            title="Verify Title XYZ",
            media_type="movie",
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Verify Title XYZ")

    def test_now_playing_empty_state_after_delete(self):
        """With no row, the endpoint still 200s and renders the polling div only."""
        playing = NowPlaying.objects.create(
            user=self.user,
            title="Verify Title 2",
            media_type="movie",
        )
        playing.delete()

        response = self.client.get(reverse("now_playing"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Verify Title 2")
        self.assertContains(response, "now-playing-banner")
        self.assertContains(response, "hx-get")

    def test_stale_now_playing_is_deleted(self):
        """A row older than the staleness window is deleted and treated as empty."""
        playing = NowPlaying.objects.create(
            user=self.user,
            title="Stale Title",
            media_type="movie",
        )
        NowPlaying.objects.filter(pk=playing.pk).update(
            updated_at=timezone.now() - timezone.timedelta(hours=5),
        )

        response = self.client.get(reverse("now_playing"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Stale Title")
        self.assertFalse(NowPlaying.objects.filter(pk=playing.pk).exists())

    def test_now_playing_shows_device(self):
        """The banner says which device is playing."""
        NowPlaying.objects.create(
            user=self.user,
            title="Verify Title XYZ",
            subtitle="S01E02",
            media_type="episode",
            device="iPhone (Jellyfin Mobile)",
        )

        response = self.client.get(reverse("now_playing"))

        self.assertContains(response, "on iPhone (Jellyfin Mobile)")
        self.assertContains(response, "S01E02")

    def test_home_drops_stale_now_playing(self):
        """Home does not render a banner the poll would delete as stale."""
        playing = NowPlaying.objects.create(
            user=self.user,
            title="Old Title XYZ",
            media_type="movie",
        )
        NowPlaying.objects.filter(pk=playing.pk).update(
            updated_at=timezone.now() - timezone.timedelta(hours=5),
        )

        response = self.client.get(reverse("home"))

        self.assertNotContains(response, "Old Title XYZ")
        self.assertFalse(NowPlaying.objects.filter(pk=playing.pk).exists())
