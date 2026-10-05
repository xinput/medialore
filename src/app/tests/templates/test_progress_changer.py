from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from app.models import MediaTypes


class ProgressChangerNextEpisodeTests(SimpleTestCase):
    """The Continue card's progress control names the episode to watch next."""

    def _render(self, next_episode):
        media = SimpleNamespace(
            id=7,
            item=SimpleNamespace(media_type=MediaTypes.SEASON.value),
            status="In progress",
            progress=22,
            max_progress=24,
            formatted_progress="22",
            next_episode=next_episode,
        )
        return render_to_string(
            "app/components/progress_changer.html",
            {
                "media": media,
                "user": SimpleNamespace(progress_bar=True),
                "csrf_token": "x",
                "MediaTypes": MediaTypes,
            },
        )

    def test_shows_next_episode_number_and_title(self):
        """Test "Next: E23 · title" is rendered above the progress bar."""
        html = self._render({"number": 23, "title": "The Battle"})

        self.assertIn("Next: E23", html)
        self.assertIn("The Battle", html)
        self.assertLess(html.index("Next: E23"), html.index("progress-track"))

    def test_hidden_without_next_episode(self):
        """Test nothing is rendered when there is no next episode."""
        html = self._render(None)

        self.assertNotIn("Next:", html)
