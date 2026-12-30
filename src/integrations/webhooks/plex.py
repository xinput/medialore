import json
import logging
import re
from enum import StrEnum

from app.models import MediaTypes

from . import now_playing, resume
from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)


class PlexEvent(StrEnum):
    """Plex webhook event names."""

    MEDIA_PLAY = "media.play"
    MEDIA_PAUSE = "media.pause"
    MEDIA_RESUME = "media.resume"
    MEDIA_STOP = "media.stop"
    MEDIA_SCROBBLE = "media.scrobble"


# Events relevant to the live "now playing" banner. Wider than
# _is_supported_event, which only gates the tracked-media (watch history) flow.
NOW_PLAYING_EVENTS = {
    PlexEvent.MEDIA_PLAY,
    PlexEvent.MEDIA_PAUSE,
    PlexEvent.MEDIA_RESUME,
    PlexEvent.MEDIA_STOP,
    PlexEvent.MEDIA_SCROBBLE,
}


class PlexWebhookProcessor(BaseWebhookProcessor):
    """Processor for Plex webhook events."""

    def process_payload(self, payload, user):
        """Process the incoming Plex webhook payload."""
        logger.debug("Received Plex webhook payload: %s", json.dumps(payload, indent=2))

        event_type = payload.get("event")
        if event_type not in NOW_PLAYING_EVENTS:
            logger.debug("Ignoring Plex webhook event type: %s", event_type)
            return

        payload_user = payload["Account"]["title"].strip().lower()
        if not self._is_valid_user(payload_user, user):
            logger.debug(
                "Ignoring Plex webhook event for user %s: not a valid user",
                payload_user,
            )
            return

        self._update_now_playing(payload, user, event_type)

        if not self._is_supported_event(event_type):
            return

        ids = self._extract_external_ids(payload)
        logger.info("Extracted IDs from payload: %s", ids)

        raw_guids = [guid["id"] for guid in payload["Metadata"].get("Guid", [])]
        logger.info("Raw GUIDs in payload: %s", raw_guids)

        if not any(ids.values()):
            logger.warning("Ignoring Plex webhook call because no ID was found.")
            return

        self._process_media(payload, user, ids)

    def _update_now_playing(self, payload, user, event_type):
        """Create, update, or delete the user's live now-playing row."""
        stopped = event_type in {PlexEvent.MEDIA_STOP, PlexEvent.MEDIA_SCROBBLE}
        if stopped:
            now_playing.clear_now_playing(user)

        media_type = self._get_media_type(payload)
        if not media_type:
            return

        metadata = payload["Metadata"]
        if media_type == MediaTypes.TV.value:
            title = metadata.get("grandparentTitle", "")
            subtitle = now_playing.episode_subtitle(
                metadata.get("parentIndex"),
                metadata.get("index"),
            )
        else:
            title = metadata.get("title", "")
            subtitle = ""

        duration = metadata.get("duration")
        view_offset = metadata.get("viewOffset")
        progress = view_offset / duration if duration and view_offset is not None else 0
        season, episode = None, None
        if media_type == MediaTypes.TV.value:
            season, episode = metadata.get("parentIndex"), metadata.get("index")
        if stopped:
            # Where playback stopped is the resume point; a stop at the end
            # (or a scrobble) removes it.
            resume.record(
                user,
                media_type=media_type,
                fraction=1 if event_type == PlexEvent.MEDIA_SCROBBLE else progress,
                ids=self._extract_external_ids(payload),
                season=season,
                episode=episode,
                title=title,
                year=metadata.get("year"),
            )
            return

        now_playing.save_now_playing(
            user,
            media_type=media_type,
            title=title,
            subtitle=subtitle,
            progress=progress,
            paused=event_type == PlexEvent.MEDIA_PAUSE,
            ids=self._extract_external_ids(payload),
            device=now_playing.device_label(
                (payload.get("Player") or {}).get("title"),
            ),
            season=season,
            episode=episode,
            year=metadata.get("year"),
        )

    def _is_supported_event(self, event_type):
        return event_type in {PlexEvent.MEDIA_PLAY, PlexEvent.MEDIA_SCROBBLE}

    def _is_valid_user(self, payload_user, user):
        stored_usernames = [
            u.strip().lower()
            for u in (user.plex_usernames or "").split(",")
            if u.strip()
        ]
        logger.debug(
            "Checking if payload user '%s' is in stored usernames: %s",
            payload_user,
            stored_usernames,
        )
        return payload_user in stored_usernames

    def _is_played(self, payload):
        return payload["event"] == PlexEvent.MEDIA_SCROBBLE

    def _get_media_type(self, payload):
        media_type = payload["Metadata"].get("type")
        if not media_type:
            return None

        return self.MEDIA_TYPE_MAPPING.get(media_type.title())

    def _get_media_title(self, payload):
        """Get media title from payload."""
        title = None

        if self._get_media_type(payload) == MediaTypes.TV.value:
            series_name = payload["Metadata"].get("grandparentTitle")
            season_number = payload["Metadata"].get("parentIndex")
            episode_number = payload["Metadata"].get("index")
            title = f"{series_name} S{season_number:02d}E{episode_number:02d}"

        elif self._get_media_type(payload) == MediaTypes.MOVIE.value:
            title = payload["Metadata"].get("title")

        return title

    def _get_episode_number(self, payload):
        return payload["Metadata"].get("index")

    def _extract_external_ids(self, payload):
        guids = payload["Metadata"].get("Guid", [])
        guid = payload["Metadata"].get("guid", None)

        def get_id(prefix):
            return next(
                (
                    guid["id"].replace(f"{prefix}://", "")
                    for guid in guids
                    if guid["id"].startswith(f"{prefix}://")
                ),
                None,
            )

        def extract_hama_anidb_id(guid):
            """Extract the AniDB ID from a Hama agent GUID string.

            e.g., "com.plexapp.agents.hama://anidb-12834/1/2?lang=en" -> "12834"
            """
            if guid and "hama://anidb-" in guid:
                match = re.search(r"anidb-(\d+)", guid)
                if match:
                    return match.group(1)
            return None

        return {
            "tmdb_id": get_id("tmdb"),
            "imdb_id": get_id("imdb"),
            "tvdb_id": get_id("tvdb"),
            "anidb_id": extract_hama_anidb_id(guid),
        }
