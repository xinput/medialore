from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.discover import anime
from app.providers import anime_mappings
from users.models import User

MAPPING = {
    "tmdb_show:100:s0": {"tvdb_show:900:s0": {}},
    "tmdb_show:100:s1": {"tvdb_show:901:s1": {}},
    "tmdb_show:200:s0": {"tvdb_show:950:s0": {}},
    "tmdb_show:300:s1": {"mal:5": {}, "tvdb_show:777:s2": {}},
    "tmdb_movie:10494": {"mal:437": {}},
    "tmdb_movie:11": {"anidb:1:R": {}, "mal:12": {}},
    "tvdb_show:901:s1": {"mal:1": {}},
}


class AnimeIndexTests(TestCase):
    """Tests for the anime reverse index and track-key resolution."""

    def setUp(self):
        """Reset cache and create a user."""
        cache.clear()
        self.user = User.objects.create_user(username="u", password="p")  # noqa: S106

    def _patch(self, **kw):
        return patch.object(anime_mappings, "fetch_mapping_data", **kw)

    def test_index_maps_show_and_movie(self):
        """Index agrees with the mapping helpers."""
        with self._patch(return_value=MAPPING):
            index = anime.anime_index()
        tvdb = anime_mappings.get_tvdb_id_from_tmdb_show(MAPPING, 100)
        self.assertEqual(index["tv:100"], ("tvdb", "animeseries", str(tvdb)))
        self.assertEqual(index["tv:300"], ("tvdb", "animeseries", "777"))
        for tmdb_id in (10494, 11):
            mal = anime_mappings.get_mal_id_from_tmdb_movie(MAPPING, tmdb_id)[0]
            self.assertEqual(index[f"movie:{tmdb_id}"], ("mal", "anime", str(mal)))
        self.assertNotIn("tv:999", index)

    def test_index_skips_season_zero(self):
        """Season-0 descriptors are ignored."""
        with self._patch(return_value=MAPPING):
            index = anime.anime_index()
        self.assertNotIn("tv:200", index)
        self.assertIsNone(anime_mappings.get_tvdb_id_from_tmdb_show(MAPPING, 200))

    def test_resolve_respects_anime_disabled(self):
        """Disabled anime falls back to TMDB."""
        with self._patch(return_value=MAPPING):
            self.assertEqual(
                anime.resolve(self.user, "tv", "100"),
                ("tvdb", "animeseries", "901"),
            )
            self.user.anime_enabled = False
            self.assertEqual(
                anime.resolve(self.user, "tv", "100"), ("tmdb", "tv", "100")
            )
            self.user.anime_enabled = True
            self.assertEqual(
                anime.resolve(self.user, "tv", "555"), ("tmdb", "tv", "555")
            )

    def test_mapping_fetch_failure_falls_back(self):
        """Fetch failure falls back, warns, and is not cached."""
        with (
            self._patch(side_effect=RuntimeError("boom")),
            self.assertLogs("app.discover.anime", level="WARNING"),
        ):
            key = anime.resolve(self.user, "movie", "10494")
        self.assertEqual(key, ("tmdb", "movie", "10494"))
        self.assertIsNone(cache.get(anime.INDEX_CACHE_KEY))
        with self._patch(return_value=MAPPING):
            self.assertEqual(
                anime.resolve(self.user, "movie", "10494"), ("mal", "anime", "437")
            )
