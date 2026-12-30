"""Resume points: where a user stopped a title part way.

The media-server webhooks record them; the Silo plugin imports them (see
integrations.silo_state). A title is identified by its external ids, so
recording one needs no metadata lookup.
"""

import logging

from django.utils import timezone

from app.models import MediaTypes
from events.models import ResumePoint

logger = logging.getLogger(__name__)

# Below this share nothing worth resuming was played; a start from the
# beginning leaves an existing resume point alone. From this share on the
# title counts as finished and its resume point is removed.
MIN_FRACTION = 0.01
FINISHED_FRACTION = 0.95

ID_NAMESPACES = ("tmdb", "imdb", "tvdb")


def clean_ids(ids):
    """Return {"tmdb": …, "imdb": …, "tvdb": …} without empty values.

    Accepts the webhook processors' {"tmdb_id": …} form too.
    """
    out = {}
    for namespace in ID_NAMESPACES:
        value = (ids or {}).get(namespace) or (ids or {}).get(f"{namespace}_id")
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str) and value.strip():
            out[namespace] = value.strip()
    return out


def _media_type(media_type):
    if media_type in (MediaTypes.TV.value, ResumePoint.MediaType.EPISODE):
        return ResumePoint.MediaType.EPISODE
    if media_type in (MediaTypes.MOVIE.value, ResumePoint.MediaType.MOVIE):
        return ResumePoint.MediaType.MOVIE
    return None


def _first(ids):
    return next(((ns, ids[ns]) for ns in ID_NAMESPACES if ids.get(ns)), None)


def title_key(media_type, ids, series_ids=None, season=None, episode=None):
    """Return a stable key for a title, or None if it has no usable id.

    A movie is keyed by its first id; an episode by its series' first id and
    its numbers, else by its own first id.
    """
    if media_type == ResumePoint.MediaType.MOVIE:
        found = _first(ids)
        return f"movie:{found[0]}:{found[1]}" if found else None
    if media_type == ResumePoint.MediaType.EPISODE:
        series = _first(series_ids or {})
        if series and season is not None and episode is not None:
            return f"episode:{series[0]}:{series[1]}:{int(season)}:{int(episode)}"
        found = _first(ids)
        return f"episode:{found[0]}:{found[1]}" if found else None
    return None


def record(
    user,
    *,
    media_type,
    fraction,
    ids,
    series_ids=None,
    season=None,
    episode=None,
    title="",
    year=None,
    at=None,
):
    """Save where playback stopped, or remove the point if it finished.

    fraction is the share of the runtime played, 0 to 1.
    """
    kind = _media_type(media_type)
    ids = clean_ids(ids)
    series_ids = clean_ids(series_ids)
    key = title_key(kind, ids, series_ids, season, episode)
    if key is None or fraction is None:
        return
    if fraction >= FINISHED_FRACTION:
        ResumePoint.objects.filter(user=user, key=key).delete()
        return
    if fraction < MIN_FRACTION:
        return

    is_episode = kind == ResumePoint.MediaType.EPISODE
    try:
        ResumePoint.objects.update_or_create(
            user=user,
            key=key,
            defaults={
                "media_type": kind,
                "title": title or "",
                "year": year if isinstance(year, int) and year > 0 else None,
                "ids": ids,
                "series_ids": series_ids if is_episode else {},
                "season": season if is_episode else None,
                "episode": episode if is_episode else None,
                "percent": round(fraction * 100, 2),
                "updated_at": at or timezone.now(),
            },
        )
    except Exception:
        # A resume point is a convenience; it must never fail a webhook.
        logger.exception("Could not save resume point %s", key)


def clear(user, *, media_type, ids, series_ids=None, season=None, episode=None):
    """Remove the title's resume point, e.g. after it was played to the end."""
    key = title_key(
        _media_type(media_type),
        clean_ids(ids),
        clean_ids(series_ids),
        season,
        episode,
    )
    if key is not None:
        ResumePoint.objects.filter(user=user, key=key).delete()
