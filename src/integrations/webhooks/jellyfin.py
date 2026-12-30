import json
import logging
from enum import StrEnum

from django.core.cache import cache
from django.utils import timezone

from app.models import MediaTypes

from . import now_playing, resume
from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)


class JellyfinEvent(StrEnum):
    """Jellyfin webhook event names."""

    PLAY = "Play"
    PAUSE = "Pause"
    RESUME = "Resume"
    STOP = "Stop"
    SCROBBLE = "Scrobble"
    MARK_PLAYED = "MarkPlayed"
    MARK_UNPLAYED = "MarkUnplayed"


# Events that drive the live "now playing" banner. Wider than
# _is_supported_event, which only gates the watch-history flow.
NOW_PLAYING_EVENTS = {
    JellyfinEvent.PLAY,
    JellyfinEvent.PAUSE,
    JellyfinEvent.RESUME,
    JellyfinEvent.STOP,
    JellyfinEvent.SCROBBLE,
}

# Jellyfin resets the resume position to 0 both when an item is played to the
# end and when playback stops inside its first MinResumePct (5% by default),
# and in the second case keeps UserData.Played from the last watch. So a Stop
# of an item watched before looks finished even when it was aborted seconds
# after starting (e.g. a lagging stream restarted several times). A real
# finish takes wall-clock time close to the runtime left at Play, so a Stop
# sooner than this share of it is an aborted start, not a play.
MIN_WATCHED_SHARE = 0.5
# How long a Play is remembered; a pause can last until the next day.
PLAY_START_TTL_SECONDS = 2 * 24 * 60 * 60
TICKS_PER_SECOND = 10_000_000


class JellyfinWebhookProcessor(BaseWebhookProcessor):
    """Processor for Jellyfin webhook events."""

    def process_payload(self, payload, user):
        """Process the incoming Jellyfin webhook payload."""
        logger.debug(
            "Processing Jellyfin webhook payload: %s",
            json.dumps(payload, indent=2),
        )

        event_type = payload.get("Event")
        if event_type in NOW_PLAYING_EVENTS:
            self._update_now_playing(payload, user, event_type)

        if not self._is_supported_event(event_type, user):
            logger.debug("Ignoring Jellyfin webhook event type: %s", event_type)
            return

        ids = self._extract_external_ids(payload)
        logger.info("Extracted IDs from payload: %s", ids)

        if not any(ids.values()):
            logger.warning("Ignoring Jellyfin webhook call because no ID was found.")
            return

        if event_type == JellyfinEvent.PLAY:
            self._remember_play_start(payload, user)
        elif event_type == JellyfinEvent.STOP and self._is_aborted_start(
            payload,
            user,
        ):
            logger.info(
                "Ignoring Jellyfin Stop shortly after Play (aborted start): %s",
                self._get_media_title(payload),
            )
            return

        self._process_media(payload, user, ids)

    def _play_start_key(self, payload, user):
        item = payload["Item"]
        item_id = item.get("Id") or json.dumps(
            item.get("ProviderIds") or {},
            sort_keys=True,
        )
        return f"jellyfin_play_start:{user.id}:{item_id}"

    def _remember_play_start(self, payload, user):
        """Store when playback started and how much runtime was left."""
        runtime = payload["Item"].get("RunTimeTicks")
        if not runtime:
            return

        play_state = (payload.get("Session") or {}).get("PlayState") or {}
        position = play_state.get("PositionTicks")
        if position is None:
            user_data = payload["Item"].get("UserData") or {}
            position = user_data.get("PlaybackPositionTicks") or 0

        remaining_seconds = max(runtime - position, 0) / TICKS_PER_SECOND
        cache.set(
            self._play_start_key(payload, user),
            {
                "started_at": timezone.now().timestamp(),
                "remaining_seconds": remaining_seconds,
            },
            timeout=PLAY_START_TTL_SECONDS,
        )

    def _is_aborted_start(self, payload, user):
        """Return True if a finished-looking Stop came too soon after Play.

        Without a remembered Play there is nothing to compare against, so the
        Stop is trusted as before.
        """
        start = cache.get(self._play_start_key(payload, user))
        if not start or not self._is_played(payload):
            return False

        cache.delete(self._play_start_key(payload, user))
        elapsed = timezone.now().timestamp() - start["started_at"]
        return elapsed < start["remaining_seconds"] * MIN_WATCHED_SHARE

    def _update_now_playing(self, payload, user, event_type):
        """Create, update, or delete the user's live now-playing row."""
        stopped = event_type in {JellyfinEvent.STOP, JellyfinEvent.SCROBBLE}
        if stopped:
            now_playing.clear_now_playing(user)

        item = payload.get("Item") or {}
        media_type = self.MEDIA_TYPE_MAPPING.get(item.get("Type"))
        if not media_type:
            return

        if media_type == MediaTypes.TV.value:
            title = item.get("SeriesName", "")
            subtitle = now_playing.episode_subtitle(
                item.get("ParentIndexNumber"),
                item.get("IndexNumber"),
            )
        else:
            title = item.get("Name", "")
            subtitle = ""

        session = payload.get("Session") or {}
        play_state = session.get("PlayState") or {}
        position = play_state.get("PositionTicks")
        runtime = item.get("RunTimeTicks")
        progress = position / runtime if runtime and position is not None else 0

        series_ids = (payload.get("Series") or {}).get("ProviderIds") or {}
        season, episode = None, None
        if media_type == MediaTypes.TV.value:
            season, episode = item.get("ParentIndexNumber"), item.get("IndexNumber")
        if stopped:
            # Where playback stopped is the resume point; a stop at the end
            # (or a Scrobble) removes it.
            resume.record(
                user,
                media_type=media_type,
                fraction=1 if event_type == JellyfinEvent.SCROBBLE else progress,
                ids=self._extract_external_ids(payload),
                series_ids={
                    "tmdb": series_ids.get("Tmdb"),
                    "tvdb": series_ids.get("Tvdb"),
                },
                season=season,
                episode=episode,
                title=title,
                year=item.get("ProductionYear"),
            )
            return

        now_playing.save_now_playing(
            user,
            media_type=media_type,
            title=title,
            subtitle=subtitle,
            progress=progress,
            paused=event_type == JellyfinEvent.PAUSE,
            ids=self._extract_external_ids(payload),
            series_tmdb_id=series_ids.get("Tmdb"),
            device=now_playing.device_label(
                session.get("DeviceName"),
                session.get("Client"),
            ),
            season=season,
            episode=episode,
            year=item.get("ProductionYear"),
        )

    def _is_supported_event(self, event_type, user=None):
        if event_type in {JellyfinEvent.PLAY, JellyfinEvent.STOP}:
            return True

        if user is None:
            return False

        if event_type == JellyfinEvent.MARK_PLAYED:
            return user.jellyfin_mark_played_enabled

        if event_type == JellyfinEvent.MARK_UNPLAYED:
            return user.jellyfin_mark_unplayed_enabled

        return False

    def _is_played(self, payload):
        if payload["Event"] == JellyfinEvent.MARK_PLAYED:
            return True

        if payload["Event"] == JellyfinEvent.MARK_UNPLAYED:
            return False

        # UserData.Played still holds the last watch, so a Play of a movie seen
        # before is a start, and a Stop that keeps a resume position is a pause.
        if payload["Event"] == JellyfinEvent.PLAY:
            return False

        user_data = payload["Item"]["UserData"]
        return bool(user_data["Played"]) and not user_data.get("PlaybackPositionTicks")

    def _is_unplayed(self, payload):
        return payload["Event"] == JellyfinEvent.MARK_UNPLAYED

    def _get_media_type(self, payload):
        return self.MEDIA_TYPE_MAPPING.get(payload["Item"].get("Type"))

    def _get_media_title(self, payload):
        """Get media title from payload."""
        title = None

        if self._get_media_type(payload) == MediaTypes.TV.value:
            series_name = payload["Item"].get("SeriesName")
            season_number = payload["Item"].get("ParentIndexNumber")
            episode_number = payload["Item"].get("IndexNumber")
            title = f"{series_name} S{season_number:02d}E{episode_number:02d}"

        elif self._get_media_type(payload) == MediaTypes.MOVIE.value:
            movie_name = payload["Item"].get("Name")
            year = payload["Item"].get("ProductionYear")

            title = f"{movie_name} ({year})" if movie_name and year else movie_name

        return title

    def _get_episode_number(self, payload):
        return payload["Item"].get("IndexNumber")

    def _extract_external_ids(self, payload):
        provider_ids = payload["Item"].get("ProviderIds", {})
        return {
            "tmdb_id": provider_ids.get("Tmdb"),
            "imdb_id": provider_ids.get("Imdb"),
            "tvdb_id": provider_ids.get("Tvdb"),
        }
