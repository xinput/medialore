import base64
import datetime as dt
import hashlib
import json
import logging
from collections import defaultdict

from cryptography.fernet import Fernet
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import CrontabSchedule, PeriodicTask
from simple_history.utils import bulk_create_with_history, bulk_update_with_history

import app
from app import helpers as app_helpers
from app.models import MediaTypes

logger = logging.getLogger(__name__)


class MediaImportError(Exception):
    """Custom exception for import errors."""


class MediaImportUnexpectedError(Exception):
    """Custom exception for unexpected import errors."""


# Media types whose progressed_at is a plain stored MonitorField rather than
# a computed property. TV/Season/AnimeSeries/AnimeSeason compute
# progressed_at from their episodes' real end_date and must never have it
# assigned directly. Episode/AnimeEpisode have no progressed_at field at all.
MEDIA_TYPES_WITH_STORED_PROGRESSED_AT = frozenset(
    {
        MediaTypes.MOVIE.value,
        MediaTypes.ANIME.value,
        MediaTypes.MANGA.value,
        MediaTypes.GAME.value,
        MediaTypes.BOOK.value,
        MediaTypes.COMIC.value,
        MediaTypes.BOARDGAME.value,
    },
)


def backdate_media_instance(instance, media_type, history_date):
    """Backdate a freshly-built import instance to a real historical date.

    Always backdates the historical audit-trail snapshot (`_history_date`,
    read by django-simple-history to timestamp the record it creates).

    For media types whose `progressed_at` is a plain stored field, also
    backdates `progressed_at` itself - otherwise it silently falls back to
    `MonitorField`'s own default, which is the import's run time, not the
    media's real watched date.
    """
    instance._history_date = history_date
    if media_type in MEDIA_TYPES_WITH_STORED_PROGRESSED_AT:
        instance.progressed_at = history_date


def get_existing_media(user):
    """Get all existing media for the user to check against during import."""
    excluded_types = [
        MediaTypes.SEASON.value,
        MediaTypes.EPISODE.value,
        MediaTypes.ANIME_SEASON.value,
        MediaTypes.ANIME_EPISODE.value,
    ]
    valid_types = [
        value
        for value in MediaTypes.values
        if value not in excluded_types and app_helpers.model_exists("app", value)
    ]
    existing = defaultdict(lambda: defaultdict(dict))

    for media_type in valid_types:
        media_model = apps.get_model(app_label="app", model_name=media_type)

        for media in media_model.objects.filter(user=user).select_related("item"):
            existing[media_type][media.item.source].setdefault(
                media.item.media_id,
                media,
            )

    counts = [
        f"{media_type}: {sum(len(source_dict) for source_dict in media_dict.values())}"
        for media_type, media_dict in existing.items()
    ]
    logger.debug("Existing media for user %s: %s", user.username, ", ".join(counts))
    return existing


def should_process_media(
    existing_media,
    to_delete,
    media_type,
    source,
    media_id,
    *,
    mode,
):
    """Determine if a media item should be processed based on mode."""
    exists = media_id in existing_media[media_type][source]

    if mode == "new" and exists:
        # In "new" mode, skip if media already exists
        logger.debug(
            "Skipping existing %s: %s (mode: new)",
            media_type,
            media_id,
        )
        return False

    if mode == "overwrite" and exists:
        # In "overwrite" mode, add to the deletion list
        logger.debug(
            "Adding existing %s to deletion list: %s (mode: overwrite)",
            media_type,
            media_id,
        )
        to_delete[media_type][source].add(media_id)

    return True


def replaced_only(to_delete, bulk_media):
    """Return to_delete limited to rows this import recreates.

    Overwrite mode queues an existing row for deletion as soon as it is
    seen, before the replacement is known to build (a provider 404 or an
    invalid row skips it). Deleting those would lose the user's data with
    nothing in its place. Seasons and episodes share their show's media_id,
    so a rebuilt child also counts as a replacement for its parent.
    """
    recreated = {
        (media.item.source, str(media.item.media_id))
        for media_list in bulk_media.values()
        for media in media_list
    }
    return {
        media_type: {
            source: {
                media_id
                for media_id in media_ids
                if (source, str(media_id)) in recreated
            }
            for source, media_ids in sources.items()
        }
        for media_type, sources in to_delete.items()
    }


def save_import(
    user,
    to_delete,
    bulk_media,
    bulk_updates=None,
    update_fields=None,
):
    """Apply an import's deletes, creates and updates as one transaction."""
    with transaction.atomic():
        cleanup_existing_media(replaced_only(to_delete, bulk_media), user)
        bulk_create_media(bulk_media, user)
        if bulk_updates:
            bulk_update_media(bulk_updates, update_fields, user)


def cleanup_existing_media(to_delete, user):
    """Delete existing media if in overwrite mode."""
    for media_type, sources in to_delete.items():
        if not sources:
            continue

        model = apps.get_model(app_label="app", model_name=media_type)
        total_deleted = 0

        for source, media_ids in sources.items():
            if not media_ids:
                continue

            deleted_count, _ = model.objects.filter(
                item__media_id__in=media_ids,
                item__source=source,
                user=user,
            ).delete()
            total_deleted += deleted_count

        if total_deleted > 0:
            logger.info(
                "Deleted %s %s objects for user %s in overwrite mode",
                total_deleted,
                media_type,
                user,
            )


def update_season_references(seasons, user):
    """Update season references with actual TV instances.

    When bulk_create skips existing TV shows, seasons would still reference
    the unsaved TV instances. This updates those references to point to
    the existing TV shows in the database, preventing the ValueError about
    unsaved related objects during bulk creation of seasons.
    """
    # Get existing TV shows from database
    existing_tv = {
        tv.item.media_id: tv
        for tv in app.models.TV.objects.filter(
            user=user,
            item__media_id__in=[season.item.media_id for season in seasons],
        )
    }

    # Update references
    for season in seasons:
        media_id = season.item.media_id
        if media_id in existing_tv:
            season.related_tv = existing_tv[media_id]
            logger.debug(
                "Updated new season %s with existing TV %s",
                season,
                existing_tv[media_id],
            )


def update_episode_references(episodes, user):
    """Update episode references with actual Season instances.

    When bulk_create skips existing seasons, episodes would still reference
    the unsaved season instances. This updates those references to point to
    the existing seasons in the database, preventing the ValueError about
    unsaved related objects during bulk creation of episodes.
    """
    # Create mapping of season instances
    existing_seasons = {
        (season.item.media_id, season.item.season_number): season
        for season in app.models.Season.objects.filter(
            user=user,
            item__media_id__in={episode.item.media_id for episode in episodes},
        )
    }

    # Update references
    for episode in episodes:
        season_key = (
            episode.item.media_id,
            episode.item.season_number,
        )
        if season_key in existing_seasons:
            episode.related_season = existing_seasons[season_key]
            logger.debug(
                "Updated new episode %s with existing season %s",
                episode,
                existing_seasons[season_key],
            )


def update_animeseason_references(animeseasons, user):
    """Update anime season references with actual AnimeSeries instances.

    Mirrors update_season_references for the TVDB-backed anime models.
    """
    existing_series = {
        series.item.media_id: series
        for series in app.models.AnimeSeries.objects.filter(
            user=user,
            item__media_id__in=[season.item.media_id for season in animeseasons],
        )
    }

    for season in animeseasons:
        media_id = season.item.media_id
        if media_id in existing_series:
            season.related_series = existing_series[media_id]
            logger.debug(
                "Updated new anime season %s with existing series %s",
                season,
                existing_series[media_id],
            )


def update_animeepisode_references(animeepisodes, user):
    """Update anime episode references with actual AnimeSeason instances.

    Mirrors update_episode_references for the TVDB-backed anime models.
    """
    existing_seasons = {
        (season.item.media_id, season.item.season_number): season
        for season in app.models.AnimeSeason.objects.filter(
            user=user,
            item__media_id__in={episode.item.media_id for episode in animeepisodes},
        )
    }

    for episode in animeepisodes:
        season_key = (
            episode.item.media_id,
            episode.item.season_number,
        )
        if season_key in existing_seasons:
            episode.related_season = existing_seasons[season_key]
            logger.debug(
                "Updated new anime episode %s with existing season %s",
                episode,
                existing_seasons[season_key],
            )


# Parent types must be created (and have real pks) before the child types
# that reference them. bulk_media_list's own key order can't be trusted for
# this: a key's position is set by whichever media type happens to be
# appended to first, which depends on import-time data (e.g. an episode
# whose season already exists in the DB never touches bulk_media[SEASON],
# so SEASON's key may not appear until a later, brand-new show needs one -
# landing it after EPISODE's key even though episodes depend on it).
MEDIA_TYPE_CREATION_ORDER = [
    MediaTypes.TV.value,
    MediaTypes.SEASON.value,
    MediaTypes.EPISODE.value,
    MediaTypes.ANIME_SERIES.value,
    MediaTypes.ANIME_SEASON.value,
    MediaTypes.ANIME_EPISODE.value,
]


def inherit_repeat_scores(bulk_media, model):
    """Give unscored imported repeats the score their item already has.

    bulk_create skips Media.save(), so reconcile_score_with_repeats never runs
    for imported rows. Without this, an imported rewatch of an already-rated
    movie would show up as "Not rated" next to its rated repeats.
    """
    if not any(field.name == "score" for field in model._meta.get_fields()):
        return

    unscored = [
        media
        for media in bulk_media
        if media.score is None and media.item_id is not None
    ]
    if not unscored:
        return

    scores = {}
    for user_id, item_id, score in model.objects.filter(
        user_id__in={media.user_id for media in unscored},
        item_id__in={media.item_id for media in unscored},
        score__isnull=False,
    ).values_list("user_id", "item_id", "score"):
        scores.setdefault((user_id, item_id), score)

    for media in unscored:
        media.score = scores.get((media.user_id, media.item_id))


def bulk_create_media(bulk_media_list, user):
    """Bulk create all media objects."""
    ordered_media_types = sorted(
        bulk_media_list.keys(),
        key=lambda media_type: (
            MEDIA_TYPE_CREATION_ORDER.index(media_type)
            if media_type in MEDIA_TYPE_CREATION_ORDER
            else len(MEDIA_TYPE_CREATION_ORDER)
        ),
    )
    for media_type in ordered_media_types:
        bulk_media = bulk_media_list[media_type]
        if not bulk_media:
            continue

        model = apps.get_model(app_label="app", model_name=media_type)

        logger.info("Bulk importing %s", media_type)

        # Update references for seasons and episodes
        if media_type == MediaTypes.SEASON.value:
            logger.info("Updating references for season to existing TV shows")
            update_season_references(bulk_media, user)
        elif media_type == MediaTypes.EPISODE.value:
            logger.info(
                "Updating references for episodes to existing TV seasons",
            )
            update_episode_references(bulk_media, user)
        elif media_type == MediaTypes.ANIME_SEASON.value:
            logger.info("Updating references for anime seasons to existing series")
            update_animeseason_references(bulk_media, user)
        elif media_type == MediaTypes.ANIME_EPISODE.value:
            logger.info(
                "Updating references for anime episodes to existing anime seasons",
            )
            update_animeepisode_references(bulk_media, user)

        inherit_repeat_scores(bulk_media, model)

        created = bulk_create_with_history(
            bulk_media,
            model,
            batch_size=500,
            default_user=user,
        )

        # On databases other than Postgres, bulk_create_with_history can't
        # report new primary keys back onto the original (still-unsaved)
        # instances - it returns a separately-fetched list instead (see its
        # own docstring). A later media type in this same import run may
        # already hold a reference to one of those exact original instances
        # (e.g. an episode's related_season pointing at a freshly-built
        # season) and needs a real pk on it before ITS bulk_create runs, or
        # Django refuses to save it as an unsaved related object.
        for original, saved in zip(bulk_media, created, strict=True):
            if original.pk is None:
                original.pk = saved.pk


def bulk_update_media(bulk_media_list, fields_by_media_type, user):
    """Bulk update media objects with history tracking."""
    for media_type, bulk_media in bulk_media_list.items():
        if not bulk_media:
            continue

        fields = fields_by_media_type.get(media_type)
        if not fields:
            logger.warning(
                "Skipping bulk update for %s without configured fields",
                media_type,
            )
            continue

        model = apps.get_model(app_label="app", model_name=media_type)

        logger.info("Bulk updating %s", media_type)
        bulk_update_with_history(
            bulk_media,
            model,
            fields=fields,
            batch_size=500,
            default_user=user,
        )


def create_import_schedule(
    username,
    request,
    mode,
    frequency,
    import_time,
    *,
    source,
    token=None,
    task_kwargs=None,
):
    """Create an import schedule."""
    try:
        import_time = (
            dt.datetime.strptime(import_time, "%H:%M")
            .astimezone(
                timezone.get_default_timezone(),
            )
            .time()
        )
    except ValueError:
        messages.error(request, "Invalid import time.")
        return

    task_name = f"Import from {source} for {username} at {import_time} {frequency}"
    if PeriodicTask.objects.filter(name=task_name).exists():
        messages.error(
            request,
            "The same import task is already scheduled.",
        )
        return

    crontab, _ = CrontabSchedule.objects.get_or_create(
        hour=import_time.hour,
        minute=import_time.minute,
        day_of_week="*" if frequency == "daily" else "*/2",
        timezone=timezone.get_default_timezone(),
    )

    kwargs = {
        "username": username,
        "user_id": request.user.id,
        "mode": mode,
    }

    if token:
        kwargs["token"] = token
    if task_kwargs:
        kwargs.update(task_kwargs)

    # Create new periodic task
    PeriodicTask.objects.create(
        name=task_name,
        task=f"Import from {source}",
        crontab=crontab,
        kwargs=json.dumps(kwargs),
        start_time=timezone.now(),
    )
    messages.success(request, f"{source} import task scheduled.")


def join_with_commas_and(items):
    """Join a list of items with commas and 'and'."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def fernet():
    """Derive a stable 32-byte key from Django's SECRET_KEY.

    Uses SHA-256 then urlsafe_b64encode to satisfy Fernet.
    """
    digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value):
    """Return url-safe encrypted string."""
    return fernet().encrypt(value.encode()).decode()


def decrypt(token):
    """Decrypt value that was encrypted with `encrypt`."""
    return fernet().decrypt(token.encode()).decode()
