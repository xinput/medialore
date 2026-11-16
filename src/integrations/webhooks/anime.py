import logging

from django.utils import timezone

import app
from app.models import MediaTypes, Sources, Status

from .episodes import claim_play

logger = logging.getLogger(__name__)


class AnimeWebhookMixin:
    """Anime-specific webhook processing."""

    def _handle_anime_movie(self, tmdb_id, payload, user):
        """Handle an anime movie playback event.

        Detection (routing here at all) is MAL/AniBridge-based, but metadata
        - title, image - comes from TMDB, matching how TVDB-native anime
        series/seasons source their metadata from TVDB rather than MAL.
        """
        if self._is_unplayed(payload):
            current_instance = self._get_current_instance(
                app.models.Anime,
                tmdb_id,
                Sources.TMDB.value,
                MediaTypes.ANIME.value,
                user,
            )
            self._delete_media_instance(current_instance, "anime")
            return

        anime_metadata = app.providers.tmdb.movie(tmdb_id)
        anime_item, _ = app.models.Item.objects.update_or_create(
            media_id=tmdb_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            defaults={
                "title": anime_metadata["title"],
                "title_en": anime_metadata["title_en"],
                "image": anime_metadata["image"],
            },
        )

        current_instance = self._get_current_instance(
            app.models.Anime,
            tmdb_id,
            Sources.TMDB.value,
            MediaTypes.ANIME.value,
            user,
        )
        anime_played = self._is_played(payload)
        if anime_played and not claim_play(user, anime_item):
            logger.info("Skipping duplicate anime movie play: %s", anime_item)
            return

        progress = 1 if anime_played else 0
        now = timezone.now().replace(second=0, microsecond=0)

        if current_instance and current_instance.status != Status.COMPLETED.value:
            current_instance.progress = progress

            if anime_played:
                current_instance.end_date = now
                current_instance.status = Status.COMPLETED.value

            elif current_instance.status != Status.IN_PROGRESS.value:
                current_instance.start_date = now
                current_instance.status = Status.IN_PROGRESS.value

            if current_instance.tracker.changed():
                current_instance.save()
                logger.info(
                    "Updated existing anime movie instance to status: %s",
                    current_instance.status,
                )
            else:
                logger.debug(
                    "No changes detected for existing anime movie instance: %s",
                    current_instance.item,
                )
        else:
            app.models.Anime.objects.create(
                item=anime_item,
                user=user,
                progress=progress,
                status=Status.COMPLETED.value
                if anime_played
                else Status.IN_PROGRESS.value,
                start_date=now if not anime_played else None,
                end_date=now if anime_played else None,
            )
            logger.info(
                "Created new anime movie instance with status: %s",
                Status.COMPLETED.value if anime_played else Status.IN_PROGRESS.value,
            )
