import logging

from django.utils import timezone

import app
from app.models import MediaTypes, Sources, Status
from app.providers import anime_mappings
from app.providers import tvdb as tvdb_provider

from .episodes import seconds_since_duplicate_play

logger = logging.getLogger(__name__)


class TVWebhookMixin:
    """TV-specific webhook processing."""

    def _process_tv(self, payload, user, ids):  # noqa: C901, PLR0912
        anidb_id = ids.get("anidb_id")
        if user.anime_enabled and anidb_id:
            mapping_data = anime_mappings.fetch_mapping_data()
            episode_number = self._get_episode_number(payload)
            classification = None

            if not episode_number:
                logger.warning(
                    "No episode number found for AniDB ID: %s",
                    anidb_id,
                )
            else:
                mal_id, mal_episode_number = anime_mappings.get_mal_id_from_anidb(
                    mapping_data,
                    anidb_id,
                    episode_number,
                )
                if mal_id is not None:
                    classification = anime_mappings.classify_mal_mapping(
                        mapping_data,
                        mal_id,
                        mal_episode_number,
                    )

            if (
                classification is not None
                and classification.outcome == anime_mappings.SINGLE_CLEAN_CANDIDATE
            ):
                logger.info(
                    "Detected anime via AniDB ID: %s. "
                    "Matching TVDB ID: %s, Season: %d, Episode: %d",
                    anidb_id,
                    classification.tvdb_id,
                    classification.season_number,
                    classification.episode_number,
                )
                self._handle_anime_episode(
                    classification.tvdb_id,
                    classification.season_number,
                    classification.episode_number,
                    payload,
                    user,
                )
                return

            if episode_number:
                logger.info(
                    "AniDB ID %s did not resolve to a single TVDB target, "
                    "falling through to TV processing",
                    anidb_id,
                )

        tvdb_episode_id = ids.get("tvdb_id")
        if tvdb_episode_id:
            tvdb_episode = tvdb_provider.episode_by_id(int(tvdb_episode_id))
            if not tvdb_episode:
                logger.warning(
                    "No TVDB episode metadata found for TVDB episode ID: %s",
                    tvdb_episode_id,
                )
            elif self._process_tvdb_episode(
                tvdb_episode, tvdb_episode_id, payload, user
            ):
                return
        else:
            logger.debug("No TVDB episode ID found for TV episode")

        imdb_id = ids.get("imdb_id")
        if imdb_id and self._process_imdb_episode(imdb_id, payload, user):
            return

        if imdb_id:
            logger.warning("No matching TMDB ID found for IMDB ID: %s", imdb_id)
        else:
            logger.warning("No TVDB or IMDB ID found for TV episode")

    def _process_tvdb_episode(self, tvdb_episode, tvdb_episode_id, payload, user):
        """Process a TV episode using TVDB metadata."""
        if user.anime_enabled:
            mapping_data = anime_mappings.fetch_mapping_data()
            if anime_mappings.is_tvdb_anime_season(
                mapping_data,
                tvdb_episode["series_id"],
                tvdb_episode["season_number"],
            ) or self._tracks_anime_series(tvdb_episode["series_id"], user):
                logger.info(
                    "Detected anime episode via TVDB ID: %s, Season: %d, Episode: %d",
                    tvdb_episode["series_id"],
                    tvdb_episode["season_number"],
                    tvdb_episode["episode_number"],
                )
                self._handle_anime_episode(
                    tvdb_episode["series_id"],
                    tvdb_episode["season_number"],
                    tvdb_episode["episode_number"],
                    payload,
                    user,
                )
                return True

        media_id, season_number, episode_number = self._find_tv_media_id(
            tvdb_episode_id,
            "tvdb_id",
        )
        if not media_id:
            media_id = tvdb_provider.series_tmdb_id(tvdb_episode["series_id"])
            season_number = tvdb_episode["season_number"]
            episode_number = tvdb_episode["episode_number"]

        if not media_id:
            logger.warning(
                "No matching TMDB ID found for TVDB episode ID: %s", tvdb_episode_id
            )
            return False

        logger.info(
            "Detected TV episode via TMDB ID: %s, Season: %d, Episode: %d",
            media_id,
            season_number,
            episode_number,
        )
        self._handle_tmdb_episode(
            media_id, season_number, episode_number, payload, user
        )
        return True

    def _process_imdb_episode(self, imdb_id, payload, user):
        """Process a TV episode using IMDB as a TVDB fallback."""
        media_id, season_number, episode_number = self._find_tv_media_id(
            imdb_id,
            "imdb_id",
        )
        if not media_id:
            return False

        logger.info(
            "Detected TV episode via IMDB ID: %s, TMDB ID: %s, Season: %d, Episode: %d",
            imdb_id,
            media_id,
            season_number,
            episode_number,
        )
        self._handle_tmdb_episode(
            media_id, season_number, episode_number, payload, user
        )
        return True

    def _tracks_anime_series(self, tvdb_id, user):
        """Return whether the user already tracks this TVDB series as anime.

        Covers anime AniBridge doesn't map yet (or a cached mapping older
        than the show): a show the user added as anime stays anime.
        """
        return app.models.AnimeSeries.objects.filter(
            item__media_id=str(tvdb_id),
            item__source=Sources.TVDB.value,
            item__media_type=MediaTypes.ANIME_SERIES.value,
            user=user,
        ).exists()

    def _handle_tmdb_episode(
        self,
        media_id,
        season_number,
        episode_number,
        payload,
        user,
    ):
        """Handle a TMDB-resolved episode, routing anime to its TVDB season."""
        if user.anime_enabled:
            tvdb_target = anime_mappings.get_tvdb_episode_from_tmdb(
                anime_mappings.fetch_mapping_data(),
                media_id,
                season_number,
                episode_number,
            )
            if tvdb_target:
                logger.info(
                    "Detected anime via TMDB ID: %s S%02dE%02d. "
                    "Matching TVDB ID: %s, Season: %d, Episode: %d",
                    media_id,
                    season_number,
                    episode_number,
                    *tvdb_target,
                )
                self._handle_anime_episode(*tvdb_target, payload, user)
                return

        self._handle_tv_episode(media_id, season_number, episode_number, payload, user)

    def _find_tv_media_id(self, external_id, external_source):
        """Find TMDB TV episode metadata from an external ID."""
        if external_id:
            response = app.providers.tmdb.find(external_id, external_source)
            if response.get("tv_episode_results"):
                result = response["tv_episode_results"][0]
                return (
                    result.get("show_id"),
                    result.get("season_number"),
                    result.get("episode_number"),
                )
        return None, None, None

    def _handle_tv_episode(
        self,
        media_id,
        season_number,
        episode_number,
        payload,
        user,
    ):
        """Handle TV episode playback event."""
        if self._is_unplayed(payload):
            self._delete_tv_episode(media_id, season_number, episode_number, user)
            return

        tv_metadata = app.providers.tmdb.tv_with_seasons(media_id, [season_number])
        season_metadata = tv_metadata[f"season/{season_number}"]

        tv_item, _ = app.models.Item.objects.update_or_create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={
                "title": tv_metadata["title"],
                "title_en": tv_metadata["title_en"],
                "image": tv_metadata["image"],
            },
        )

        tv_instance, tv_created = app.models.TV.objects.get_or_create(
            item=tv_item,
            user=user,
            defaults={"status": Status.IN_PROGRESS.value},
        )

        if tv_created:
            logger.info("Created new TV instance: %s", tv_metadata["title"])
        # Status is deliberately left alone otherwise - forcing it to
        # In Progress here used to run ahead of Episode.save()'s own
        # completion check, so rewatching an episode of an already-Completed
        # show manufactured a fake Completed -> In Progress -> Completed
        # cycle and fired a spurious "marked as completed automatically"
        # toast on every single rewatch. Episode.save() already handles
        # every real transition correctly on its own.

        season_item, _ = app.models.Item.objects.update_or_create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=season_number,
            defaults={
                "title": tv_metadata["title"],
                "title_en": tv_metadata["title_en"],
                "image": season_metadata["image"],
            },
        )

        season_instance, season_created = app.models.Season.objects.get_or_create(
            item=season_item,
            user=user,
            related_tv=tv_instance,
            defaults={"status": Status.IN_PROGRESS.value},
        )

        if season_created:
            logger.info(
                "Created new season instance: %s S%02d",
                tv_metadata["title"],
                season_number,
            )
        # See the tv_instance comment above - same reasoning applies here.

        episode_item = season_instance.get_episode_item(episode_number, season_metadata)

        if self._is_played(payload):
            now = timezone.now().replace(second=0, microsecond=0)
            time_diff = seconds_since_duplicate_play(
                app.models.Episode,
                episode_item,
                season_instance,
                now,
            )
            if time_diff is not None:
                logger.info(
                    "Skipping duplicate episode record "
                    "(time difference: %d seconds): %s S%02dE%02d",
                    time_diff,
                    tv_metadata["title"],
                    season_number,
                    episode_number,
                )
            else:
                app.models.Episode.objects.create(
                    item=episode_item,
                    related_season=season_instance,
                    end_date=now,
                )
                logger.info(
                    "Marked episode as played: %s S%02dE%02d",
                    tv_metadata["title"],
                    season_number,
                    episode_number,
                )
        else:
            logger.debug(
                "Episode not marked as played: %s S%02dE%02d",
                tv_metadata["title"],
                season_number,
                episode_number,
            )

    def _delete_tv_episode(self, media_id, season_number, episode_number, user):
        """Delete the latest tracked episode instance for an unplayed event."""
        episode = (
            app.models.Episode.objects.filter(
                related_season__user=user,
                item__media_id=media_id,
                item__source=Sources.TMDB.value,
                item__media_type=MediaTypes.EPISODE.value,
                item__season_number=season_number,
                item__episode_number=episode_number,
            )
            .order_by("-end_date", "-created_at")
            .first()
        )

        if not episode:
            logger.debug(
                "Episode marked as unplayed but no instance exists: %s S%02dE%02d",
                media_id,
                season_number,
                episode_number,
            )
            return

        episode.delete()
        logger.info(
            "Marked episode as unplayed: %s S%02dE%02d",
            media_id,
            season_number,
            episode_number,
        )
