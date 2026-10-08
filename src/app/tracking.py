"""Start tracking media for a user: new entries, seasons for episode watches."""

import logging

from django.apps import apps

from app.concerts import snapshot as concert_snapshot
from app.metadata_sync import upsert_item
from app.models import (
    ANIME_HIERARCHY_MEDIA_TYPES,
    AnimeSeason,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
)
from app.providers import anime_mappings, services

logger = logging.getLogger(__name__)


def reclassify_anime_movie(media_type, media_id, source, user):
    """Detect a fresh TMDB Movie track that's actually anime.

    Manually tracking a TMDB search result never went through the
    anime-mapping check webhooks/imports already do at write time (see
    MovieWebhookMixin._process_movie), so a movie without a MAL mapping yet
    at add-time stayed miscategorized as Movie until the next manual
    `migrate_anime_movies --apply` run. Only called for a fresh track (an
    existing Movie row is left alone - that's what the migrate command is
    for).
    """
    if (
        media_type != MediaTypes.MOVIE.value
        or source != Sources.TMDB.value
        or not user.anime_enabled
    ):
        return media_type

    mapping_data = anime_mappings.fetch_mapping_data()
    mal_id, _ = anime_mappings.get_mal_id_from_tmdb_movie(mapping_data, media_id)
    return MediaTypes.ANIME.value if mal_id else media_type


def new_media_instance(user, *, media_type, media_id, source, season_number=None):
    """Return an unsaved media instance for an item the user starts tracking."""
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
    if media_type == MediaTypes.CONCERT.value:
        concert_snapshot.save_snapshot(item, metadata)
    model = apps.get_model(app_label="app", model_name=media_type)
    return model(item=item, user=user)


def get_or_create_season(user, *, media_type, media_id, source, season_number):
    """Return the user's season an episode belongs to, creating it if needed.

    media_type is the season or episode type (TV or TVDB-backed anime) of
    the watched episode.
    """
    is_anime = media_type in ANIME_HIERARCHY_MEDIA_TYPES
    season_model = AnimeSeason if is_anime else Season

    try:
        return season_model.objects.get(
            item__media_id=media_id,
            item__source=source,
            item__season_number=season_number,
            item__episode_number=None,
            user=user,
        )
    except season_model.DoesNotExist:
        pass

    series_metadata = services.get_media_metadata(
        "anime_series_with_seasons" if is_anime else "tv_with_seasons",
        media_id,
        source,
        [season_number],
    )
    season_metadata = series_metadata[f"season/{season_number}"]
    show_title = season_metadata["title"] if is_anime else series_metadata["title"]
    show_title_en = "" if is_anime else series_metadata.get("title_en", "")

    item, _ = Item.objects.update_or_create(
        media_id=media_id,
        source=Sources.TVDB.value if is_anime else Sources.TMDB.value,
        media_type=(
            MediaTypes.ANIME_SEASON.value if is_anime else MediaTypes.SEASON.value
        ),
        season_number=season_number,
        defaults={
            "title": show_title,
            "title_en": show_title_en,
            "image": season_metadata["image"],
        },
    )
    season = season_model.objects.create(
        item=item,
        user=user,
        score=None,
        status=Status.IN_PROGRESS.value,
        notes="",
    )
    logger.info("%s did not exist, it was created successfully.", season)
    return season
