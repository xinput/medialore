"""Guard: a change to the shape of cached provider metadata needs a cache bump.

Provider metadata dicts are cached in Redis for ``CACHE_TIMEOUT`` (24 h). When
a provider starts returning a new key, pages keep reading the old cached dicts
without it until they expire. Bumping ``CACHES["default"]["VERSION"]`` in
``config/settings.py`` makes every reader miss the old entries at once.

This test records the keys each provider returns, together with the cache
version they belong to. When it fails because the keys changed, bump the cache
version, then update ``CACHE_VERSION`` and the key sets below.
"""

from pathlib import Path

import pytest
from django.test import TestCase

from app.providers import igdb, mal, mangaupdates, tmdb
from config import settings as production_settings

CASSETTES = Path(__file__).resolve().parent / "cassettes" / "test_metadata"

# The cache version the key sets below were recorded for.
CACHE_VERSION = 19

EXPECTED_KEYS = {
    "mal_anime": {
        "keys": [
            "details",
            "genres",
            "image",
            "max_progress",
            "media_id",
            "media_type",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "title",
        ],
        "details": [
            "broadcast",
            "end_date",
            "episodes",
            "format",
            "runtime",
            "season",
            "source",
            "start_date",
            "status",
            "studios",
        ],
    },
    "mal_manga": {
        "keys": [
            "details",
            "genres",
            "image",
            "max_progress",
            "media_id",
            "media_type",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "title",
        ],
        "details": ["end_date", "format", "number_of_chapters", "start_date", "status"],
    },
    "mangaupdates_manga": {
        "keys": [
            "details",
            "genres",
            "image",
            "max_progress",
            "media_id",
            "media_type",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "title",
        ],
        "details": [
            "authors",
            "format",
            "latest_chapter_translated",
            "status_in_country_of_origin",
            "year",
        ],
    },
    "tmdb_tv": {
        "keys": [
            "backdrop",
            "details",
            "external_links",
            "genres",
            "image",
            "last_episode_season",
            "max_progress",
            "media_id",
            "media_type",
            "next_episode_season",
            "providers",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "title",
            "title_en",
            "tvdb_id",
        ],
        "details": [
            "country",
            "episodes",
            "first_air_date",
            "format",
            "languages",
            "last_air_date",
            "runtime",
            "seasons",
            "status",
            "studios",
        ],
    },
    "tmdb_movie": {
        "keys": [
            "backdrop",
            "cast",
            "details",
            "external_links",
            "genres",
            "image",
            "max_progress",
            "media_id",
            "media_type",
            "providers",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "title",
            "title_en",
            "total_cast_count",
        ],
        "details": [
            "country",
            "format",
            "languages",
            "release_date",
            "runtime",
            "runtime_minutes",
            "status",
            "studios",
        ],
    },
    "igdb_game": {
        "keys": [
            "backdrop",
            "details",
            "genres",
            "image",
            "max_progress",
            "media_id",
            "media_type",
            "related",
            "score",
            "score_count",
            "source",
            "source_url",
            "synopsis",
            "time_to_beat",
            "title",
        ],
        "details": ["companies", "format", "platforms", "release_date", "themes"],
    },
}


def _shape(metadata):
    return {
        "keys": sorted(metadata),
        "details": sorted(metadata.get("details") or {}),
    }


class CacheVersionTests(TestCase):
    """The cache version changes whenever cached metadata changes shape."""

    @pytest.mark.vcr(
        str(CASSETTES / "Metadata.test_anime.yaml"),
        str(CASSETTES / "Metadata.test_manga.yaml"),
        str(CASSETTES / "Metadata.test_mangaupdates.yaml"),
        str(CASSETTES / "Metadata.test_tv.yaml"),
        str(CASSETTES / "Metadata.test_movie.yaml"),
        str(CASSETTES / "Metadata.test_games.yaml"),
    )
    def test_metadata_shape_matches_snapshot(self):
        """Provider keys match the snapshot recorded for CACHE_VERSION."""
        shapes = {
            "mal_anime": _shape(mal.anime("1")),
            "mal_manga": _shape(mal.manga("1")),
            "mangaupdates_manga": _shape(mangaupdates.manga("72274276213")),
            "tmdb_tv": _shape(tmdb.tv("1396")),
            "tmdb_movie": _shape(tmdb.movie("10494")),
            "igdb_game": _shape(igdb.game("1942")),
        }
        self.assertEqual(
            shapes,
            EXPECTED_KEYS,
            "Provider metadata changed shape. Bump CACHES['default']['VERSION'] "
            "in config/settings.py, then update CACHE_VERSION and EXPECTED_KEYS "
            "here.",
        )

    def test_settings_use_snapshot_cache_version(self):
        """The production cache version is the one the snapshot belongs to."""
        self.assertEqual(
            production_settings.CACHES["default"]["VERSION"],
            CACHE_VERSION,
            "EXPECTED_KEYS were recorded for another cache version. Set "
            "CACHES['default']['VERSION'] in config/settings.py to CACHE_VERSION.",
        )
