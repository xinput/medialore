import contextvars
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from app.providers import anime_mappings, mal, services, tvdb

logger = logging.getLogger(__name__)

MAX_WORKERS = 8


def _map_in_context(executor, fn, items):
    """Like executor.map(), but each call runs in a copy of the caller's context.

    Worker threads don't inherit contextvars, so without this a cache-only
    page (services.cache_only()) could make live MAL requests from them.
    """
    futures = [
        executor.submit(contextvars.copy_context().run, fn, item) for item in items
    ]
    return [future.result() for future in futures]


def _merge_mal_data(season, tvdb_id):
    """Add MAL score/source/broadcast onto a season dict, if a mapping resolves."""
    mal_id = anime_mappings.cached_mal_id_from_tvdb(tvdb_id, season["season_number"])
    if mal_id is None:
        return season

    try:
        mal_data = mal.anime(mal_id)
    except services.ProviderAPIError:
        logger.debug(
            "AniBridge mapped TVDB season %s to MAL id %s, but MAL lookup failed",
            season["season_number"],
            mal_id,
        )
        return season

    season["score"] = mal_data["score"]
    season["score_count"] = mal_data["score_count"]
    season["details"] = {
        "source": mal_data["details"]["source"],
        "broadcast": mal_data["details"]["broadcast"],
    }
    return season


def _series_recommendations(seasons, tvdb_id):
    """Return MAL recommendations sourced from the earliest MAL-mapped season."""
    mapped_seasons = sorted(
        (
            season
            for season in seasons
            if season["season_number"] != 0 and season.get("score") is not None
        ),
        key=lambda season: season["season_number"],
    )
    for season in mapped_seasons:
        mal_id = anime_mappings.cached_mal_id_from_tvdb(
            tvdb_id,
            season["season_number"],
        )
        if mal_id is None:
            continue
        try:
            mal_data = mal.anime(mal_id)
        except services.ProviderAPIError:
            continue
        return mal_data.get("related", {}).get("recommendations", [])
    return []


def series(media_id):
    """Return anime series metadata: TVDB structure, MAL score/source/broadcast per season."""  # noqa: E501, W505
    data = tvdb.series(media_id)
    if data is None:
        return None

    seasons = data["related"]["seasons"]
    if not seasons:
        return data

    merge = partial(_merge_mal_data, tvdb_id=media_id)
    with ThreadPoolExecutor(max_workers=min(len(seasons), MAX_WORKERS)) as executor:
        data["related"]["seasons"] = _map_in_context(executor, merge, seasons)

    recommendations = _series_recommendations(seasons, media_id)
    if recommendations:
        data["related"]["recommendations"] = recommendations
    return data


def series_with_seasons(media_id, season_numbers):
    """Return per-season episode metadata, with MAL score/source/broadcast merged in."""
    data = tvdb.series_with_seasons(media_id, season_numbers)
    if not data:
        return data

    seasons_to_merge = [
        data[f"season/{season_number}"]
        for season_number in season_numbers
        if data.get(f"season/{season_number}") is not None
    ]
    if not seasons_to_merge:
        return data

    merge = partial(_merge_mal_data, tvdb_id=media_id)
    workers = min(len(seasons_to_merge), MAX_WORKERS)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        _map_in_context(executor, merge, seasons_to_merge)
    return data


def episode(media_id, season_number, episode_number):
    """Return single-episode metadata. No MAL merge — that's season-level only."""
    return tvdb.episode(media_id, season_number, episode_number)
