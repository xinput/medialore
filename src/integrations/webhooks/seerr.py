import logging

import app
from app.models import MediaTypes, Sources, Status
from app.providers import anime_mappings, services

logger = logging.getLogger(__name__)

# These are the only two notification_type values that mean "this request is
# approved and should be fulfilled" (manual approval and auto-approval, per
# Seerr's actual logs - confirm against your own instance if this ever
# silently stops firing again, since exact spelling isn't documented);
# everything else (pending, declined, available, issues, ...) is irrelevant.
APPROVED_NOTIFICATION_TYPES = frozenset({"MEDIA_APPROVED", "MEDIA_AUTO_APPROVED"})


class SeerrWebhookProcessor:
    """Add an approved Seerr request to Medialore as Planning.

    Unlike the Plex/Jellyfin/Emby processors, this doesn't fit the play/
    pause/scrobble state machine BaseWebhookProcessor is built around - a
    Seerr request is a one-shot "someone wants this" event, not a stream of
    playback updates - so it's a small, self-contained processor instead.
    """

    def process_payload(self, payload, user):
        """Process a Seerr webhook payload, adding an approved request as Planning."""
        notification_type = payload.get("notification_type")
        if notification_type not in APPROVED_NOTIFICATION_TYPES:
            logger.debug("Ignoring Seerr notification type: %s", notification_type)
            return

        media_type = payload.get("media_type")
        tmdb_id = payload.get("tmdb_id")

        if not tmdb_id:
            logger.warning("Seerr webhook missing tmdb_id, skipping")
            return

        if media_type == MediaTypes.MOVIE.value:
            self._handle_movie(str(tmdb_id), user)
        elif media_type == MediaTypes.TV.value:
            self._handle_tv(str(tmdb_id), user)
        else:
            logger.warning("Unsupported Seerr media_type: %s", media_type)

    def _handle_movie(self, tmdb_id, user):
        """Handle an approved movie request, detecting anime like _process_movie."""
        media_type = MediaTypes.MOVIE.value
        model = app.models.Movie

        if user.anime_enabled:
            mapping_data = anime_mappings.fetch_mapping_data()
            mal_id, _ = anime_mappings.get_mal_id_from_tmdb_movie(mapping_data, tmdb_id)
            if mal_id:
                media_type = MediaTypes.ANIME.value
                model = app.models.Anime

        self._add_as_planning(model, media_type, tmdb_id, user)

    def _handle_tv(self, tmdb_id, user):
        """Handle an approved TV request, detecting anime like _process_tv.

        Anime series are TVDB-native in Medialore, so an anime request lands
        as a TVDB AnimeSeries instead of a TMDB TV show - the same place
        Plex/Jellyfin scrobbles of that show end up.
        """
        if user.anime_enabled:
            tvdb_id = self._get_anime_tvdb_id(tmdb_id)
            if tvdb_id:
                self._add_as_planning(
                    app.models.AnimeSeries,
                    MediaTypes.ANIME_SERIES.value,
                    tvdb_id,
                    user,
                    source=Sources.TVDB.value,
                )
                return

        self._add_as_planning(app.models.TV, MediaTypes.TV.value, tmdb_id, user)

    def _get_anime_tvdb_id(self, tmdb_id):
        """Return the TVDB series ID if AniBridge maps any of its seasons to anime."""
        mapping_data = anime_mappings.fetch_mapping_data()

        # A sequel TMDB lists as its own show (Cyberpunk: Edgerunners 2) is
        # a later season of the original series on TVDB, so TMDB's own TVDB
        # ID can be missing or point elsewhere. AniBridge knows the pairing.
        tvdb_id = anime_mappings.get_tvdb_id_from_tmdb_show(mapping_data, tmdb_id)
        if tvdb_id:
            logger.info(
                "Detected anime Seerr request: TMDB %s -> TVDB %s", tmdb_id, tvdb_id
            )
            return str(tvdb_id)

        metadata = services.get_media_metadata(
            MediaTypes.TV.value,
            tmdb_id,
            Sources.TMDB.value,
            [None],
        )
        tvdb_id = metadata.get("tvdb_id")
        if not tvdb_id:
            return None

        # Season 0 (specials) alone doesn't make a show anime.
        prefix = f"tvdb_show:{tvdb_id}:s"
        is_anime = any(
            key.startswith(prefix) and key != f"{prefix}0" for key in mapping_data
        )
        if not is_anime:
            return None

        logger.info(
            "Detected anime Seerr request: TMDB %s -> TVDB %s", tmdb_id, tvdb_id
        )
        return str(tvdb_id)

    def _add_as_planning(
        self,
        model,
        media_type,
        media_id,
        user,
        source=Sources.TMDB.value,
    ):
        """Create (or leave alone, if already tracked) a Planning row for this item."""
        metadata = services.get_media_metadata(
            media_type,
            media_id,
            source,
            [None],
        )
        item, _ = app.models.Item.objects.update_or_create(
            media_id=media_id,
            source=source,
            media_type=media_type,
            defaults={
                "title": metadata["title"],
                "title_en": metadata.get("title_en", ""),
                "image": metadata["image"],
            },
        )

        if model.objects.filter(item=item, user=user).exists():
            logger.info(
                "%s already tracked for %s, skipping Seerr request",
                item,
                user,
            )
            return

        model.objects.create(item=item, user=user, status=Status.PLANNING.value)
        logger.info("Added %s as Planning from Seerr request", item)
