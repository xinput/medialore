import logging

from django.utils import timezone

import app
from app.models import MediaTypes, Sources, Status

logger = logging.getLogger(__name__)


class AnimeEpisodeWebhookMixin:
    """TVDB-native anime episode webhook processing."""

    def _handle_anime_episode(
        self,
        tvdb_id,
        season_number,
        episode_number,
        payload,
        user,
    ):
        """Handle a TVDB-native anime episode playback event."""
        tvdb_id = str(tvdb_id)

        if self._is_unplayed(payload):
            self._delete_anime_episode(tvdb_id, season_number, episode_number, user)
            return

        if not self._is_played(payload):
            logger.debug(
                "Anime episode not marked as played: TVDB %s S%02dE%02d",
                tvdb_id,
                season_number,
                episode_number,
            )
            return

        series_with_seasons_metadata = app.providers.services.get_media_metadata(
            "anime_series_with_seasons",
            tvdb_id,
            Sources.TVDB.value,
            [season_number],
        )
        season_metadata = series_with_seasons_metadata[f"season/{season_number}"]

        season_item, _ = app.models.Item.objects.update_or_create(
            media_id=tvdb_id,
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=season_number,
            defaults={
                "title": season_metadata["title"],
                "image": season_metadata["image"],
            },
        )

        related_season, season_created = app.models.AnimeSeason.objects.get_or_create(
            item=season_item,
            user=user,
            defaults={
                "status": Status.IN_PROGRESS.value,
                "score": None,
                "notes": "",
            },
        )

        if season_created:
            logger.info(
                "Created new anime season instance: %s S%02d",
                season_metadata["title"],
                season_number,
            )
        # Status is deliberately left alone otherwise - forcing it to
        # In Progress here used to run ahead of AnimeEpisode.save()'s own
        # completion check, so rewatching an episode of an already-Completed
        # season manufactured a fake Completed -> In Progress -> Completed
        # cycle and fired a spurious "marked as completed automatically"
        # toast on every single rewatch. AnimeEpisode.save() already
        # handles every real transition correctly on its own.

        episode_item = related_season.get_episode_item(episode_number, season_metadata)

        now = timezone.now().replace(second=0, microsecond=0)
        latest_episode = (
            app.models.AnimeEpisode.objects.filter(
                item=episode_item,
                related_season=related_season,
            )
            .order_by("-end_date")
            .first()
        )

        # check for duplicate episode records,
        # sometimes webhooks are triggered multiple times #689
        if latest_episode and latest_episode.end_date:
            time_diff = abs((now - latest_episode.end_date).total_seconds())
            threshold = 5
            if time_diff < threshold:
                logger.info(
                    "Skipping duplicate anime episode record "
                    "(time difference: %d seconds): %s S%02dE%02d",
                    time_diff,
                    season_metadata["title"],
                    season_number,
                    episode_number,
                )
                return

        related_season.watch(episode_number, now)
        logger.info(
            "Marked anime episode as played: %s S%02dE%02d",
            season_metadata["title"],
            season_number,
            episode_number,
        )

    def _delete_anime_episode(self, tvdb_id, season_number, episode_number, user):
        """Delete the latest tracked anime episode instance for an unplayed event."""
        tvdb_id = str(tvdb_id)

        try:
            related_season = app.models.AnimeSeason.objects.get(
                item__media_id=tvdb_id,
                item__source=Sources.TVDB.value,
                item__media_type=MediaTypes.ANIME_SEASON.value,
                item__season_number=season_number,
                user=user,
            )
        except app.models.AnimeSeason.DoesNotExist:
            logger.debug(
                "Anime episode marked as unplayed but no season exists: TVDB %s S%02d",
                tvdb_id,
                season_number,
            )
            return

        related_season.unwatch(episode_number)
