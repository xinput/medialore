"""Refresh stored items from their metadata provider."""

import logging

from django.conf import settings
from django.core.cache import cache

from app.item_facts import apply_facts
from app.models import SEASON_MEDIA_TYPES, Item, MediaTypes, Sources
from app.providers import services, tmdb, tvdb

logger = logging.getLogger(__name__)


class SyncTooSoonError(Exception):
    """Raised when an item was synced only seconds ago."""


def upsert_item(metadata, *, media_id, source, media_type, season_number=None):
    """Create or update an Item from provider metadata and return it."""
    item, _ = Item.objects.update_or_create(
        media_id=media_id,
        source=source,
        media_type=media_type,
        season_number=season_number,
        defaults={
            "title": metadata["title"],
            "title_en": metadata.get("title_en", ""),
            "image": metadata["image"],
        },
    )
    return apply_facts(item, media_type, metadata)


def sync_item(source, media_type, media_id, season_number=None):
    """Drop the cached metadata of an item, fetch it again and store it.

    For seasons, the stored episode items get the new title and images too.
    Returns the display title of the synced item. Raises SyncTooSoonError when
    the cached metadata is only seconds old.
    """
    cache_keys = _metadata_cache_keys(source, media_type, media_id, season_number)

    ttl = cache.ttl(cache_keys[0])
    logger.debug("%s - Cache TTL for: %s", cache_keys[0], ttl)

    if ttl is not None and ttl > (settings.CACHE_TIMEOUT - 3):
        msg = "The data was recently synced, please wait a few seconds."
        raise SyncTooSoonError(msg)

    for cache_key in cache_keys:
        deleted = cache.delete(cache_key)
        logger.debug("%s - Old cache deleted: %s", cache_key, deleted)

    metadata = services.get_media_metadata(
        media_type,
        media_id,
        source,
        [season_number],
    )
    item = upsert_item(
        metadata,
        media_id=media_id,
        source=source,
        media_type=media_type,
        season_number=season_number,
    )
    title = metadata["title"]
    if season_number:
        title += f" - Season {season_number}"

    if media_type in SEASON_MEDIA_TYPES:
        _sync_episode_items(
            metadata,
            title=title,
            source=source,
            media_type=media_type,
            media_id=media_id,
            season_number=season_number,
        )

    item.fetch_releases(delay=False)
    return title


def _metadata_cache_keys(source, media_type, media_id, season_number):
    """Return the cache keys that hold an item's provider metadata.

    TVDB anime seasons have no cache entry of their own: they are built from
    the cached series data and episode list, so those are the keys to drop.
    """
    if source == Sources.TVDB.value and media_type in (
        MediaTypes.ANIME_SERIES.value,
        MediaTypes.ANIME_SEASON.value,
    ):
        return [
            tvdb.series_cache_key(media_id),
            tvdb.series_episodes_cache_key(media_id),
        ]

    cache_key = f"{source}_{media_type}_{media_id}"
    if media_type in SEASON_MEDIA_TYPES:
        cache_key += f"_{season_number}"
    return [cache_key]


def _sync_episode_items(
    metadata,
    *,
    title,
    source,
    media_type,
    media_id,
    season_number,
):
    """Copy the season's title and each episode's image onto stored episodes."""
    is_anime = media_type == MediaTypes.ANIME_SEASON.value
    process_episodes = tvdb.process_episodes if is_anime else tmdb.process_episodes
    episode_media_type = (
        MediaTypes.ANIME_EPISODE.value if is_anime else MediaTypes.EPISODE.value
    )
    metadata["episodes"] = process_episodes(
        metadata,
        [],
    )

    # Create a dictionary of existing episodes keyed by episode number
    existing_episodes = {
        ep.episode_number: ep
        for ep in Item.objects.filter(
            source=source,
            media_type=episode_media_type,
            media_id=media_id,
            season_number=season_number,
        )
    }

    episodes_to_update = []
    for episode_data in metadata["episodes"]:
        episode_item = existing_episodes.get(episode_data["episode_number"])
        if episode_item is not None:
            episode_item.title = metadata["title"]
            episode_item.image = episode_data["image"]
            apply_facts(
                episode_item,
                episode_media_type,
                metadata,
                episode_number=episode_data["episode_number"],
                save=False,
            )
            episodes_to_update.append(episode_item)

    logger.info(
        "Found %s existing episodes to update for %s",
        len(episodes_to_update),
        title,
    )

    if episodes_to_update:
        updated_count = Item.objects.bulk_update(
            episodes_to_update,
            [
                "title",
                "image",
                "runtime_minutes",
                "release_year",
                "genres",
                "facts_checked_at",
            ],
            batch_size=100,
        )
        logger.info(
            "Successfully updated %s episodes for %s",
            updated_count,
            title,
        )
