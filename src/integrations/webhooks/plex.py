import json
import logging
import re
from enum import StrEnum

from django.conf import settings

import events.models
from app.models import MediaTypes, Sources
from app.providers import services as provider_services
from app.providers import tvdb as tvdb_provider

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
        if event_type in {PlexEvent.MEDIA_STOP, PlexEvent.MEDIA_SCROBBLE}:
            events.models.NowPlaying.objects.filter(user=user).delete()
            return

        media_type = self._get_media_type(payload)
        if not media_type:
            return

        metadata = payload["Metadata"]
        if media_type == MediaTypes.TV.value:
            title = metadata.get("grandparentTitle", "")
            season_number = metadata.get("parentIndex")
            episode_number = metadata.get("index")
            subtitle = (
                f"S{season_number:02d}E{episode_number:02d}"
                if season_number is not None and episode_number is not None
                else ""
            )
        else:
            title = metadata.get("title", "")
            subtitle = ""

        duration = metadata.get("duration")
        view_offset = metadata.get("viewOffset")
        progress = view_offset / duration if duration and view_offset is not None else 0
        progress = max(0.0, min(1.0, progress))

        state = (
            events.models.NowPlaying.State.PAUSED
            if event_type == PlexEvent.MEDIA_PAUSE
            else events.models.NowPlaying.State.PLAYING
        )

        ids = self._extract_external_ids(payload)
        image = self._get_now_playing_image(media_type, ids)

        events.models.NowPlaying.objects.update_or_create(
            user=user,
            defaults={
                "title": title,
                "subtitle": subtitle,
                "image": image,
                "media_type": media_type,
                "state": state,
                "progress": progress,
            },
        )

    def _get_now_playing_image(self, media_type, ids):
        """Best-effort poster lookup for the now-playing banner."""
        if media_type == MediaTypes.MOVIE.value:
            tmdb_id = ids.get("tmdb_id")
            if tmdb_id:
                try:
                    return provider_services.get_media_metadata(
                        MediaTypes.MOVIE.value,
                        tmdb_id,
                        Sources.TMDB.value,
                    )["image"]
                except Exception:
                    logger.exception("Failed to fetch movie image for now playing")
            return settings.IMG_NONE

        if media_type == MediaTypes.TV.value:
            tvdb_episode_id = ids.get("tvdb_id")
            if tvdb_episode_id:
                try:
                    tvdb_episode = tvdb_provider.episode_by_id(int(tvdb_episode_id))
                    if tvdb_episode:
                        media_id = tvdb_provider.series_tmdb_id(
                            tvdb_episode["series_id"],
                        )
                        if media_id:
                            return provider_services.get_media_metadata(
                                MediaTypes.TV.value,
                                media_id,
                                Sources.TMDB.value,
                            )["image"]
                except Exception:
                    logger.exception("Failed to fetch TV image for now playing")
            return settings.IMG_NONE

        return settings.IMG_NONE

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
