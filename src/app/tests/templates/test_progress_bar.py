from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


class ProgressBarTemplateTests(SimpleTestCase):
    """Movie/anime-movie max_progress is hardcoded to 1 (binary watched flag).

    process_progress() auto-completes a Media instance the moment progress
    reaches max_progress, so a status="In progress" row can only ever have
    progress=0 there - the proportional width branch computed 0% for every
    single in-progress movie, unconditionally.
    """

    def _render(self, *, progress, max_progress):
        media = SimpleNamespace(
            status="In progress",
            progress=progress,
            max_progress=max_progress,
        )
        user = SimpleNamespace(progress_bar=True)
        return render_to_string(
            "app/components/progress_bar.html",
            {"media": media, "user": user},
        )

    def test_movie_in_progress_renders_full_bar_not_zero_width(self):
        """A movie (max_progress=1) at progress=0 should render a full bar."""
        html = self._render(progress=0, max_progress=1)

        self.assertNotIn("width: 0%", html)
        self.assertIn("w-full", html)

    def test_multi_episode_progress_still_renders_proportional_width(self):
        """Multi-episode media should still render a proportional-width bar."""
        html = self._render(progress=3, max_progress=12)

        self.assertIn("width: 25%", html)
        self.assertNotIn("w-full", html)
