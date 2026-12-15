"""Extract per-item facts (runtime, release year, genres) from provider metadata."""

import re

from django.utils import timezone

from app.models.choices import MediaTypes

RUNTIME_MEDIA_TYPES = frozenset(
    {
        MediaTypes.MOVIE.value,
        MediaTypes.EPISODE.value,
        MediaTypes.ANIME_EPISODE.value,
        MediaTypes.ANIME.value,
    },
)

MAX_GENRES = 10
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
