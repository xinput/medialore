"""The live "now playing" banner, shared by the Plex and Jellyfin webhooks."""

import logging

from django.conf import settings

import events.models
from app.models import MediaTypes, Sources
from app.providers import services as provider_services
from app.providers import tvdb as tvdb_provider

from . import resume

logger = logging.getLogger(__name__)


def clear_now_playing(user):
    """Remove the user's banner (playback stopped or finished)."""
    events.models.NowPlaying.objects.filter(user=user).delete()


def episode_subtitle(season_number, episode_number):
    """Return "S01E02", or "" when a number is missing."""
    if season_number is None or episode_number is None:
        return ""
    return f"S{season_number:02d}E{episode_number:02d}"


def device_label(name, client=None):
    """Return "iPhone (Jellyfin Mobile)", or whichever part is set."""
    name = (name or "").strip()
    client = (client or "").strip()
    if name and client and client.lower() != name.lower():
        label = f"{name} ({client})"
    else:
        label = name or client
    return label[: events.models.NowPlaying._meta.get_field("device").max_length]


def _tmdb_image(media_type, tmdb_id):
    return provider_services.get_media_metadata(
        media_type,
        tmdb_id,
        Sources.TMDB.value,
    )["image"]


def now_playing_image(media_type, ids, series_tmdb_id=None):
    """Best-effort poster lookup for the banner.

    Movies use their TMDB id. Episodes use the series' TMDB id when the
    webhook sends it (Jellyfin), else they resolve it from the episode's
    TVDB id (Plex).
    """
    if media_type == MediaTypes.MOVIE.value:
        tmdb_id = ids.get("tmdb_id")
        if tmdb_id:
            try:
                return _tmdb_image(MediaTypes.MOVIE.value, tmdb_id)
            except Exception:
                logger.exception("Failed to fetch movie image for now playing")
        return settings.IMG_NONE

    if media_type == MediaTypes.TV.value:
        try:
            if series_tmdb_id:
                return _tmdb_image(MediaTypes.TV.value, series_tmdb_id)
            tvdb_episode_id = ids.get("tvdb_id")
            if tvdb_episode_id:
                tvdb_episode = tvdb_provider.episode_by_id(int(tvdb_episode_id))
                if tvdb_episode:
                    media_id = tvdb_provider.series_tmdb_id(tvdb_episode["series_id"])
                    if media_id:
                        return _tmdb_image(MediaTypes.TV.value, media_id)
        except Exception:
            logger.exception("Failed to fetch TV image for now playing")
        return settings.IMG_NONE

    return settings.IMG_NONE


def save_now_playing(
    user,
    *,
    media_type,
    title,
    subtitle,
    progress,
    paused,
    ids,
    series_tmdb_id=None,
    device="",
    season=None,
    episode=None,
    year=None,
    record_resume=True,
):
    """Create or update the user's banner.

    Unless record_resume is False, the position is also kept as the title's
    resume point.
    """
    if record_resume:
        resume.record(
            user,
            media_type=media_type,
            fraction=progress,
            ids=ids,
            series_ids={"tmdb": series_tmdb_id},
            season=season,
            episode=episode,
            title=title,
            year=year,
        )
    events.models.NowPlaying.objects.update_or_create(
        user=user,
        defaults={
            "title": title,
            "subtitle": subtitle,
            "image": now_playing_image(media_type, ids, series_tmdb_id),
            "media_type": media_type,
            "state": (
                events.models.NowPlaying.State.PAUSED
                if paused
                else events.models.NowPlaying.State.PLAYING
            ),
            "progress": max(0.0, min(1.0, progress)),
            "device": device,
        },
    )
