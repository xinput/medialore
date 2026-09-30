from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from app.models import MediaTypes


class TrackEpisodeTemplateTests(SimpleTestCase):
    """The Previous Watches delete form must post the episode's own type.

    Anime seasons store their plays as AnimeEpisode rows, so posting
    media_type=episode for them looks up the wrong model and 404s.
    """

    def _render(self, media_type):
        media = SimpleNamespace(
            media_id="371310",
            season_number=3,
            source="tvdb",
            media_type=media_type,
        )
        episode = SimpleNamespace(
            title="Episode 1",
            image="",
            episode_number=1,
            runtime_minutes=None,
            history=[SimpleNamespace(id=42, end_date=None)],
        )
        request = SimpleNamespace(path="/details/", user=SimpleNamespace())
        return render_to_string(
            "app/components/fill_track_episode.html",
            {
                "request": request,
                "media": media,
                "episode": episode,
                "episode_title": "Episode 1",
            },
        )

    def test_anime_season_deletes_anime_episode(self):
        """Watches listed on an anime season delete AnimeEpisode rows."""
        html = self._render(MediaTypes.ANIME_SEASON.value)

        self.assertIn('name="media_type" value="animeepisode"', html)
        self.assertNotIn('name="media_type" value="episode"', html)

    def test_season_deletes_episode(self):
        """Watches listed on a regular season delete Episode rows."""
        html = self._render(MediaTypes.SEASON.value)

        self.assertIn('name="media_type" value="episode"', html)

    def test_episode_card_deletes_episode(self):
        """Watches listed on an episode card delete Episode rows."""
        html = self._render(MediaTypes.EPISODE.value)

        self.assertIn('name="media_type" value="episode"', html)
