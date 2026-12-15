"""Extract per-item facts (runtime, release year, genres) from provider metadata."""

import logging
import re
import time
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from app.models.choices import MediaTypes, Sources

logger = logging.getLogger(__name__)

RUNTIME_MEDIA_TYPES = frozenset(
    {
        MediaTypes.MOVIE.value,
        MediaTypes.EPISODE.value,
        MediaTypes.ANIME_EPISODE.value,
        MediaTypes.ANIME.value,
    },
)

MAX_GENRES = 10
DEFAULT_BATCH_LIMIT = 50
RETRY_AFTER = timedelta(days=7)
SEASON_FETCH_TYPES = {
    MediaTypes.EPISODE.value: "tv_with_seasons",
    MediaTypes.ANIME_EPISODE.value: "anime_series_with_seasons",
}
FACT_FIELDS = ["runtime_minutes", "release_year", "genres", "facts_checked_at"]
EPISODE_MEDIA_TYPES = frozenset(
    {MediaTypes.EPISODE.value, MediaTypes.ANIME_EPISODE.value},
)

_YEAR_RE = re.compile(r"\d{4}")
_HOURS_RE = re.compile(r"(\d+)\s*(?:hr|h)\b", re.IGNORECASE)
_MINUTES_RE = re.compile(r"(\d+)\s*(?:min|m)\b", re.IGNORECASE)


def _parse_minutes(value):
    """Return minutes from an int or a readable string ("24 min", "1h 30m")."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    if isinstance(value, str):
        hours = _HOURS_RE.search(value)
        minutes = _MINUTES_RE.search(value)
        if not (hours or minutes):
            return None
        total = (int(hours.group(1)) * 60 if hours else 0) + (
            int(minutes.group(1)) if minutes else 0
        )
        return total or None
    return None


def _find_episode(metadata, episode_number):
    if episode_number is None:
        return None
    for episode in metadata.get("episodes") or []:
        if (
            isinstance(episode, dict)
            and episode.get("episode_number") == episode_number
        ):
            return episode
    return None


def _runtime(media_type, details, episode):
    if media_type not in RUNTIME_MEDIA_TYPES:
        return None
    if media_type in EPISODE_MEDIA_TYPES:
        if episode is None:
            return None
        # TMDB season episodes carry raw "runtime", enriched ones also
        # "runtime_minutes" (and a readable "runtime" string).
        return _parse_minutes(episode.get("runtime_minutes")) or _parse_minutes(
            episode.get("runtime"),
        )
    return _parse_minutes(details.get("runtime_minutes")) or _parse_minutes(
        details.get("runtime"),
    )


def _year(media_type, metadata, details, episode):
    episode_air_date = (episode or {}).get("air_date")
    candidates = (
        episode_air_date if media_type in EPISODE_MEDIA_TYPES else None,
        details.get("release_date"),
        details.get("publish_date"),
        details.get("year"),
        metadata.get("year"),
        details.get("start_date"),
        details.get("first_air_date"),
        episode_air_date,
    )
    for value in candidates:
        if value in (None, ""):
            continue
        match = _YEAR_RE.search(str(value))
        if match:
            return int(match.group())
    return None


def _genres(metadata):
    genres = []
    for genre in metadata.get("genres") or []:
        name = genre.get("name") if isinstance(genre, dict) else genre
        if not isinstance(name, str):
            continue
        name = name.strip()
        if name and name not in genres:
            genres.append(name)
        if len(genres) == MAX_GENRES:
            break
    return genres


def facts_from_metadata(media_type, metadata, *, episode_number=None):
    """Return runtime_minutes, release_year and genres for one item.

    Never raises on missing or oddly-shaped metadata: unknown values are
    ``None`` (or ``[]`` for genres).
    """
    metadata = metadata if isinstance(metadata, dict) else {}
    details = metadata.get("details")
    details = details if isinstance(details, dict) else {}
    episode = _find_episode(metadata, episode_number)
    return {
        "runtime_minutes": _runtime(media_type, details, episode),
        "release_year": _year(media_type, metadata, details, episode),
        "genres": _genres(metadata),
    }


def apply_facts(item, media_type, metadata, *, episode_number=None, save=True):
    """Set an item's facts from metadata already in hand and stamp the check.

    A known fact is never replaced by ``None`` or ``[]``.
    """
    facts = facts_from_metadata(media_type, metadata, episode_number=episode_number)
    for field, value in facts.items():
        if value not in (None, []):
            setattr(item, field, value)
    item.facts_checked_at = timezone.now()
    if save:
        item.save(
            update_fields=[
                "runtime_minutes",
                "release_year",
                "genres",
                "facts_checked_at",
            ],
        )
    return item


def _referenced_items():
    """Return Items referenced by any user media or tracked episode row."""
    from app import models  # noqa: PLC0415

    referencing = (
        models.Movie,
        models.Anime,
        models.Game,
        models.Book,
        models.Comic,
        models.Manga,
        models.BoardGame,
        models.TV,
        models.Season,
        models.AnimeSeries,
        models.AnimeSeason,
        models.Episode,
        models.AnimeEpisode,
    )
    condition = Q()
    for model in referencing:
        condition |= Exists(model.objects.filter(item=OuterRef("pk")))
    return models.Item.objects.filter(condition)


def items_needing_facts(now):
    """Return tracked items whose facts were never checked or need a retry.

    Manual items are excluded: they have no provider to ask. A missing runtime
    is retried only for undated items and releases from last year on: older
    releases will not gain one, and retrying them forever would keep moving
    their facts for nothing.
    """
    return (
        _referenced_items()
        .exclude(source=Sources.MANUAL.value)
        .filter(
            Q(facts_checked_at__isnull=True)
            | (
                Q(
                    runtime_minutes__isnull=True,
                    media_type__in=RUNTIME_MEDIA_TYPES,
                    facts_checked_at__lt=now - RETRY_AFTER,
                )
                & (Q(release_year__isnull=True) | Q(release_year__gte=now.year - 1))
            ),
        )
        .order_by("pk")
    )


def _fetch_metadata(item):
    from app.providers import services  # noqa: PLC0415

    season_numbers = (
        [item.season_number]
        if item.media_type in (MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value)
        else None
    )
    return services.get_media_metadata(
        item.media_type,
        item.media_id,
        item.source,
        season_numbers,
    )


def _fetch_season_metadata(media_type, media_id, source, season_number):
    from app.providers import services  # noqa: PLC0415

    series = services.get_media_metadata(
        SEASON_FETCH_TYPES[media_type],
        media_id,
        source,
        [season_number],
    )
    return series[f"season/{season_number}"]


def _stamp(items, now):
    from app.models import Item  # noqa: PLC0415

    Item.objects.filter(pk__in=[item.pk for item in items]).update(
        facts_checked_at=now,
    )


def _backfill_group(key, group, now):
    """Fill one season's episode items from a single provider call."""
    from app.models import Item  # noqa: PLC0415

    try:
        metadata = _fetch_season_metadata(*key)
    except Exception:
        logger.exception("Could not fetch season facts for %s", key)
        _stamp(group, now)
        return
    try:
        for item in group:
            apply_facts(
                item,
                item.media_type,
                metadata,
                episode_number=item.episode_number,
                save=False,
            )
        Item.objects.bulk_update(group, FACT_FIELDS)
    except Exception:
        logger.exception("Could not store season facts for %s", key)
        _stamp(group, now)


def _backfill_single(pk, group, now):
    """Fill one non-episode item from its own provider call."""
    (item,) = group
    try:
        metadata = _fetch_metadata(item)
    except Exception:
        logger.exception("Could not fetch facts for item %s", pk)
        _stamp(group, now)
        return
    try:
        apply_facts(item, item.media_type, metadata)
    except Exception:
        logger.exception("Could not store facts for item %s", pk)
        _stamp(group, now)


def backfill_batch(limit=DEFAULT_BATCH_LIMIT, pause=0.5):
    """Fill facts for up to ``limit`` tracked items and return how many ran.

    Episodes of one season share a single provider call. Provider errors
    stamp the items as checked so one bad item cannot block the queue; the
    7-day retry rule picks up runtime types again later.
    """
    from app.models import Item  # noqa: PLC0415

    now = timezone.now()
    # Manual items have no provider: just mark them checked.
    Item.objects.filter(
        pk__in=_referenced_items().filter(
            source=Sources.MANUAL.value,
            facts_checked_at__isnull=True,
        ),
    ).update(facts_checked_at=now)

    items = list(items_needing_facts(now)[:limit])

    episode_groups = {}
    singles = []
    unfetchable = []
    for item in items:
        if item.media_type in EPISODE_MEDIA_TYPES:
            if item.season_number is None:
                unfetchable.append(item)
                continue
            key = (item.media_type, item.media_id, item.source, item.season_number)
            episode_groups.setdefault(key, []).append(item)
        else:
            singles.append(item)

    if unfetchable:
        # No season to ask the provider about: only stamp them.
        _stamp(unfetchable, now)

    jobs = [(_backfill_group, key, group) for key, group in episode_groups.items()]
    jobs += [(_backfill_single, item.pk, [item]) for item in singles]
    for index, (job, key, group) in enumerate(jobs):
        if index and pause:
            time.sleep(pause)
        job(key, group, now)

    return len(items)
