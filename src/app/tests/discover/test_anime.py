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
        """Fetch failure falls back and warns; no index is cached."""
        with (
            self._patch(side_effect=RuntimeError("boom")),
            self.assertLogs("app.discover.anime", level="WARNING"),
        ):
            key = anime.resolve(self.user, "movie", "10494")
        self.assertEqual(key, ("tmdb", "movie", "10494"))
        self.assertIsNone(cache.get(anime.INDEX_CACHE_KEY))

    def test_fetch_failure_is_remembered_until_marker_expires(self):
        """Repeat calls fail fast without refetching until the marker expires."""
        self.assertEqual(anime.INDEX_FAILURE_TIMEOUT, 300)
        with self._patch(side_effect=RuntimeError("boom")) as fetch:
            with self.assertRaises(anime.AnimeIndexUnavailable) as first:
                anime.anime_index()
            self.assertIsInstance(first.exception.__cause__, RuntimeError)
            with self.assertRaisesMessage(
                anime.AnimeIndexUnavailable, "failed recently"
            ):
                anime.anime_index()
        self.assertEqual(fetch.call_count, 1)
        self.assertIsNone(cache.get(anime.INDEX_CACHE_KEY))

        cache.delete(anime.INDEX_FAILURE_CACHE_KEY)  # the 300 s marker expired
        with self._patch(return_value=MAPPING) as fetch:
            self.assertEqual(
                anime.resolve(self.user, "movie", "10494"), ("mal", "anime", "437")
            )
        fetch.assert_called_once_with()

    def test_failure_marker_set_for_timeout(self):
        """The failure marker is stored with the 300 s timeout."""
        with (
            self._patch(side_effect=RuntimeError("boom")),
            patch.object(anime.cache, "set") as cache_set,
            self.assertRaises(anime.AnimeIndexUnavailable),
        ):
            anime.anime_index()
        cache_set.assert_called_once_with(
            anime.INDEX_FAILURE_CACHE_KEY, 1, anime.INDEX_FAILURE_TIMEOUT
        )


class ResolverTests(TestCase):
    """Tests for the per-call resolver."""

    def setUp(self):
        """Reset cache and create a user."""
        cache.clear()
        self.user = User.objects.create_user(username="u", password="p")  # noqa: S106

    def test_resolver_maps_like_resolve(self):
        """The resolver maps keys exactly like resolve."""
        with patch.object(anime_mappings, "fetch_mapping_data", return_value=MAPPING):
            resolve_key = anime.resolver(self.user)
            for media_type, tmdb_id in (("tv", "100"), ("movie", "11"), ("tv", "9")):
                self.assertEqual(
                    resolve_key(media_type, tmdb_id),
                    anime.resolve(self.user, media_type, tmdb_id),
                )

    def test_resolver_fetches_once_on_failure(self):
        """A failing fetch is tried once and warned once for many lookups."""
        with (
            patch.object(
                anime_mappings,
                "fetch_mapping_data",
                side_effect=RuntimeError("boom"),
            ) as fetch,
            self.assertLogs("app.discover.anime", level="WARNING") as logs,
        ):
            resolve_key = anime.resolver(self.user)
            keys = [resolve_key("tv", str(i)) for i in range(20)]
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(keys[3], ("tmdb", "tv", "3"))

    def test_resolver_skips_fetch_when_anime_disabled(self):
        """Disabled anime never fetches the mapping."""
        self.user.anime_enabled = False
        with patch.object(anime_mappings, "fetch_mapping_data") as fetch:
            key = anime.resolver(self.user)("tv", "100")
        self.assertEqual(key, ("tmdb", "tv", "100"))
        fetch.assert_not_called()
