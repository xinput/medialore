from django.test import TestCase

from app import config
from app.models import MediaTypes, Sources


class AnimeMediaTypeConfigTests(TestCase):
    """Test MEDIA_TYPE_CONFIG entries for the new anime media types."""

    def test_anime_series_config_uses_tvdb(self):
        """Test the new anime_series media type is configured for TVDB."""
        self.assertEqual(
            config.get_sources(MediaTypes.ANIME_SERIES.value),
            [Sources.TVDB],
        )
        self.assertEqual(
            config.get_default_source_name(MediaTypes.ANIME_SERIES.value),
            Sources.TVDB,
        )

    def test_anime_season_and_episode_config_uses_tvdb(self):
        """Test anime_season/anime_episode media types are configured for TVDB."""
        anime_types = (MediaTypes.ANIME_SEASON.value, MediaTypes.ANIME_EPISODE.value)
        for media_type in anime_types:
            self.assertEqual(config.get_sources(media_type), [Sources.TVDB])
            self.assertEqual(config.get_default_source_name(media_type), Sources.TVDB)

    def test_anime_season_unit_is_episode(self):
        """Test anime_season reports the same Episode unit TV's season does."""
        self.assertEqual(
            config.get_unit(MediaTypes.ANIME_SEASON.value, short=True),
            "E",
        )
        self.assertEqual(
            config.get_unit(MediaTypes.ANIME_SEASON.value, short=False),
            "Episode",
        )
