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

    def test_shows_title_above_episode_number(self):
        """Test the title sits on the line above "E23", both above the bar."""
        html = self._render({"number": 23, "title": "The Battle"})

        self.assertNotIn("Next", html)
        self.assertLess(html.index("The Battle"), html.index("E23"))
        self.assertLess(html.index("E23"), html.index("progress-track"))

    def test_number_only_when_title_missing(self):
        """Test only "E23" shows when the provider has no episode name."""
        html = self._render({"number": 23, "title": None})

        self.assertIn("E23", html)

    def test_hidden_without_next_episode(self):
        """Test nothing is rendered when there is no next episode."""
        html = self._render(None)

        self.assertNotIn("E23", html)
