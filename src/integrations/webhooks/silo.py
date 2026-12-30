"""Playback events from the Silo media server's Medialore plugin.

The plugin (xinput/silo-plugin-watchprovider-medialore) posts one JSON object
per event to /webhook/silo/<token>:

    {
      "event_id": "…",            stable across retries; repeats are ignored
      "event": "start" | "pause" | "stop",
      "occurred_at": "2026-12-30T20:15:00Z",   optional, ISO 8601
      "completed": true,          stop only: Silo counts the playback finished
      "position_seconds": 600, "duration_seconds": 6000,   optional
      "device": "Living Room TV", optional
      "media": {
        "type": "movie" | "episode",
        "title": "…", "year": 1996,
        "ids": {"tmdb": "…", "imdb": "…", "tvdb": "…"},
        "series": {"title": "…", "ids": {…}},   episode only
        "season": 1, "episode": 1               episode only
      }
    }

Unlike media-server webhooks, Silo decides itself whether playback finished,
sends when it happened, and retries with the same event id, so this processor
trusts "completed", dates watches with "occurred_at", and ignores repeats.
"""

import logging
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from app.models import MediaTypes

from . import now_playing
from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)

EVENTS = {"start", "pause", "stop"}
MEDIA_TYPES = {"movie": MediaTypes.MOVIE.value, "episode": MediaTypes.TV.value}

# How long an event id is remembered. Silo retries a failed event for far
# less than this.
EVENT_ID_TTL_SECONDS = 7 * 24 * 60 * 60
# A start or pause older than this describes playback that is long over, so it
# does not touch the Now Playing banner.
NOW_PLAYING_MAX_AGE = timedelta(minutes=10)
# A clock running ahead on the Silo host must not date a watch in the future.
MAX_CLOCK_SKEW = timedelta(minutes=5)
MAX_EVENT_ID_LENGTH = 200

APPLIED = "applied"
DUPLICATE = "duplicate"


class SiloPayloadError(ValueError):
    """The payload is not a valid Silo playback event."""


class SiloWebhookProcessor(BaseWebhookProcessor):
    """Processor for Silo playback events."""

    def process_payload(self, payload, user):
        """Apply one event and return APPLIED or DUPLICATE."""
        self._validate(payload)

        key = f"silo_event:{user.id}:{payload['event_id']}"
        if not cache.add(key, value=True, timeout=EVENT_ID_TTL_SECONDS):
            logger.info("Ignoring repeated Silo event %s", payload["event_id"])
            return DUPLICATE

        try:
            self._apply(payload, user)
        except Exception:
            # Let Silo's retry of this event through.
            cache.delete(key)
            raise
        return APPLIED

    def _apply(self, payload, user):
        event = payload["event"]
        if event == "stop":
            now_playing.clear_now_playing(user)
        elif self._is_recent(payload):
            self._update_now_playing(payload, user)

        # A pause changes nothing in the history. A start or an unfinished
        # stop marks the title in progress, a finished stop logs the watch.
        if event == "pause":
            return

        ids = self._extract_external_ids(payload)
        if not any(ids.values()):
            logger.warning("Ignoring Silo event without a usable id")
            return
        self._process_media(payload, user, ids)

    def _validate(self, payload):
        event_id = payload.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            msg = "event_id is required"
            raise SiloPayloadError(msg)
        if len(event_id) > MAX_EVENT_ID_LENGTH:
            msg = "event_id is too long"
            raise SiloPayloadError(msg)
        if payload.get("event") not in EVENTS:
            msg = "event must be start, pause or stop"
            raise SiloPayloadError(msg)

        media = payload.get("media")
        if not isinstance(media, dict) or media.get("type") not in MEDIA_TYPES:
            msg = "media.type must be movie or episode"
            raise SiloPayloadError(msg)
        if not isinstance(media.get("ids", {}), dict):
            msg = "media.ids must be an object"
            raise SiloPayloadError(msg)
        if media["type"] == "episode":
            for field in ("season", "episode"):
                if not _is_number(media.get(field)):
                    msg = f"media.{field} is required for an episode"
                    raise SiloPayloadError(msg)

        occurred_at = payload.get("occurred_at")
        if occurred_at is not None and _parse_time(occurred_at) is None:
            msg = "occurred_at must be an ISO 8601 time with a timezone"
            raise SiloPayloadError(msg)

    def _is_recent(self, payload):
        occurred = _parse_time(payload.get("occurred_at"))
        return occurred is None or timezone.now() - occurred <= NOW_PLAYING_MAX_AGE

    def _update_now_playing(self, payload, user):
        media = payload["media"]
        media_type = MEDIA_TYPES[media["type"]]
        if media_type == MediaTypes.TV.value:
            series = media.get("series") or {}
            title = series.get("title") or media.get("title", "")
            subtitle = now_playing.episode_subtitle(
                media.get("season"),
                media.get("episode"),
            )
            series_tmdb_id = (series.get("ids") or {}).get("tmdb")
        else:
            title = media.get("title", "")
            subtitle = ""
            series_tmdb_id = None

        position = payload.get("position_seconds")
        duration = payload.get("duration_seconds")
        progress = 0
        if _is_number(position) and _is_number(duration) and duration > 0:
            progress = min(max(position / duration, 0), 1)

        now_playing.save_now_playing(
            user,
            media_type=media_type,
            title=title,
            subtitle=subtitle,
            progress=progress,
            paused=payload["event"] == "pause",
            ids=self._extract_external_ids(payload),
            series_tmdb_id=series_tmdb_id,
            device=now_playing.device_label(payload.get("device"), "Silo"),
        )

    def _played_at(self, payload):
        occurred = _parse_time(payload.get("occurred_at"))
        now = timezone.now()
        if occurred is None or occurred > now + MAX_CLOCK_SKEW:
            occurred = now
        return min(occurred, now).replace(second=0, microsecond=0)

    def _is_supported_event(self, event_type):
        return event_type in EVENTS

    def _is_played(self, payload):
        return payload["event"] == "stop" and payload.get("completed") is True

    def _extract_external_ids(self, payload):
        ids = payload["media"].get("ids") or {}
        return {
            "tmdb_id": _id(ids.get("tmdb")),
            "imdb_id": _id(ids.get("imdb")),
            "tvdb_id": _id(ids.get("tvdb")),
        }

    def _get_media_type(self, payload):
        return MEDIA_TYPES.get(payload["media"]["type"])

    def _get_media_title(self, payload):
        media = payload["media"]
        if media["type"] == "episode":
            series = (media.get("series") or {}).get("title") or media.get("title")
            return f"{series} S{int(media['season']):02d}E{int(media['episode']):02d}"
        year = media.get("year")
        return f"{media.get('title')} ({year})" if year else media.get("title")

    def _get_episode_number(self, payload):
        return int(payload["media"]["episode"])


def _is_number(value):
    return isinstance(value, int | float) and not isinstance(value, bool)


def _id(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = parse_datetime(value)
    except ValueError:
        return None
    if parsed is None or timezone.is_naive(parsed):
        return None
    return parsed
