"""Resolve TMDB titles to the key a user would track them under."""

import logging
from collections.abc import Callable

from django.core.cache import cache

from app.models import MediaTypes, Sources
from app.providers import anime_mappings

logger = logging.getLogger(__name__)

TrackKey = tuple[str, str, str]

INDEX_CACHE_KEY = f"{anime_mappings.CACHE_KEY}_discover_index"
SHOW_PREFIX = "tmdb_show:"
MOVIE_PREFIX = "tmdb_movie:"


def _build_index(mapping_data) -> dict[str, TrackKey]:
    """Build the TMDB to anime key index in one pass over the mapping."""
    index: dict[str, TrackKey] = {}
    for descriptor, targets in mapping_data.items():
        if descriptor.startswith(SHOW_PREFIX):
            _, tmdb_id, season = descriptor.split(":")
            key = f"tv:{tmdb_id}"
            if season == "s0" or key in index:
                continue
            for target in targets:
                provider, tvdb_id, *_ = target.split(":")
                if provider == "tvdb_show":
                    index[key] = (
                        Sources.TVDB.value,
                        MediaTypes.ANIME_SERIES.value,
                        tvdb_id,
                    )
                    break
        elif descriptor.startswith(MOVIE_PREFIX):
            tmdb_id = descriptor[len(MOVIE_PREFIX) :]
            mal_id, _ = anime_mappings._get_mal_mapping(
                mapping_data,
                descriptor,
            )
            if mal_id:
                index[f"movie:{tmdb_id}"] = (
                    Sources.MAL.value,
                    MediaTypes.ANIME.value,
                    str(mal_id),
                )
    return index


def anime_index() -> dict[str, TrackKey]:
    """Return the cached reverse index, building it from the mapping if needed."""
    index = cache.get(INDEX_CACHE_KEY)
    if index is None:
        index = _build_index(anime_mappings.fetch_mapping_data())
        cache.set(INDEX_CACHE_KEY, index)
    return index


def key_from_index(
    index: dict[str, TrackKey], media_type: str, tmdb_id: str
) -> TrackKey:
    """Return the anime key for a TMDB title, or its TMDB key when unmapped."""
    tmdb_key = (Sources.TMDB.value, media_type, tmdb_id)
    return index.get(f"{media_type}:{tmdb_id}", tmdb_key)


def resolver(user) -> Callable[[str, str], TrackKey]:
    """Return a function mapping (media_type, tmdb_id) to a track key.

    The anime index is loaded at most once, on the first lookup, and only
    when the user has anime enabled. If loading fails, one warning is logged
    and every lookup falls back to the TMDB key, so a mapping outage costs a
    single fetch attempt per resolver instead of one per title.
    """
    index: dict[str, TrackKey] | None = None if user.anime_enabled else {}

    def resolve_key(media_type: str, tmdb_id: str) -> TrackKey:
        nonlocal index
        if index is None:
            try:
                index = anime_index()
            except Exception:
                logger.warning(
                    "Anime mapping unavailable, using TMDB keys",
                    exc_info=True,
                )
                index = {}
        return key_from_index(index, media_type, tmdb_id)

    return resolve_key


def resolve(user, media_type: str, tmdb_id: str) -> TrackKey:
    """Return the track key for a TMDB title, mapping to anime when enabled."""
    return resolver(user)(media_type, tmdb_id)
