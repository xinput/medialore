"""Episodic media: TV and TVDB-backed anime series, seasons and episodes.

TV and anime mirror each other level by level, so their shared behavior
lives in SeriesMixin, SeasonMixin and EpisodeMixin.
"""

import logging
from functools import cached_property

import requests
from django.conf import settings
from django.db import models
from django.db.models import (
    Max,
)
from django.utils import timezone
from model_utils import FieldTracker
from simple_history.models import HistoricalRecords
from simple_history.utils import bulk_create_with_history, bulk_update_with_history

import app
import events
from app import providers
from app.models.choices import MediaTypes, Sources, Status, UserMessageLevel
from app.models.items import Item
from app.models.media import Media

logger = logging.getLogger(__name__)


def _is_season_unreleased(season):
    """Return True if a Planning season shouldn't block a Completed rollup.

    Keys off the locally-cached Event calendar (air dates), not episode count -
    a season can already have Episode/AnimeEpisode rows from an early watch
    while every Event for it is still in the future.
    """
    if season.status != Status.PLANNING.value:
        return False

    return not events.models.Event.objects.filter(
        item=season.item,
        content_number__isnull=False,
        datetime__lte=timezone.now(),
    ).exists()


def _compute_rollup_status(seasons):
    """Return the parent status implied by its seasons' statuses.

    Priority: In Progress > Paused > Dropped > Completed > Planning. Season 0
    (specials) never participates. An unreleased Planning season is excluded
    from the Completed check entirely.
    """
    blocking_statuses = {
        season.status
        for season in seasons
        if season.item.season_number > 0 and not _is_season_unreleased(season)
    }

    if Status.IN_PROGRESS.value in blocking_statuses:
        return Status.IN_PROGRESS.value
    if Status.PAUSED.value in blocking_statuses:
        return Status.PAUSED.value
    if Status.DROPPED.value in blocking_statuses:
        return Status.DROPPED.value
    if blocking_statuses and blocking_statuses <= {Status.COMPLETED.value}:
        return Status.COMPLETED.value
    return Status.PLANNING.value


def recompute_series_status(series):
    """Recompute series.status from its seasons; persist + return it if changed."""
    target_status = _compute_rollup_status(series._seasons.select_related("item"))
    if series.status == target_status:
        return None

    series.status = target_status
    bulk_update_with_history(
        [series],
        type(series),
        fields=["status"],
        default_user=series.user,
    )
    return target_status


def _child_item_title_defaults(parent_item, *, copy_title_en):
    """Return the title fields a season or episode item inherits from its parent."""
    defaults = {"title": parent_item.title}
    if copy_title_en:
        defaults["title_en"] = parent_item.title_en
    return defaults


def _has_planning_metadata(season_data):
    """Return whether an unreleased season is known well enough to plan.

    Providers list announced seasons before they have an air date or poster;
    such a stub would sit in Planning with nothing to show.
    """
    image = season_data.get("image")
    return bool(
        season_data.get("first_air_date") and image and image != settings.IMG_NONE,
    )


class SeriesMixin:
    """Behavior shared by TV and AnimeSeries.

    TV and TVDB-backed anime mirror each other: a series has seasons and a
    season has episodes. The logic lives here once; each model only names its
    own pieces through the class attributes below.
    """

    # Reverse accessor from the series to its seasons.
    seasons_related_name = None
    # ForeignKey on the season model that points back to the series.
    season_parent_field = None
    season_media_type = None
    # get_media_metadata() type that returns several seasons with episodes.
    with_seasons_metadata_type = None
    # Whether season and episode items copy the series' English title.
    copies_title_en = False

    @property
    def _seasons(self):
        return getattr(self, self.seasons_related_name)

    @property
    def season_model(self):
        """Return the season model of this series type."""
        return self._meta.get_field(self.seasons_related_name).related_model

    @property
    def episode_model(self):
        """Return the episode model of this series type."""
        return self.season_model._meta.get_field("episodes").related_model

    def _item_title_defaults(self):
        return _child_item_title_defaults(self.item, copy_title_en=self.copies_title_en)

    def _save_and_sync_seasons(self, *args, **kwargs):
        """Save the series, then start, drop or complete its seasons."""
        if self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

        super(Media, self).save(*args, **kwargs)

        if self.tracker.has_changed("status"):
            if self.status == Status.COMPLETED.value:
                self._completed()

            elif self.status == Status.DROPPED.value:
                self._mark_in_progress_seasons_as_dropped()

            elif (
                self.status == Status.IN_PROGRESS.value
                and not self._seasons.filter(status=Status.IN_PROGRESS.value).exists()
            ):
                self._start_next_available_season()

            elif self.status == Status.PLANNING.value and not self._seasons.exists():
                self._start_planning_season()

            self.item.fetch_releases(delay=True)

    @property
    def progress(self):
        """Return the total episodes watched for the series."""
        return sum(
            season.progress
            for season in self._seasons.all()
            if season.item.season_number != 0
        )

    @property
    def last_watched(self):
        """Return the latest watched episode in SxxExx format."""
        watched_episodes = [
            {
                "season": season.item.season_number,
                "episode": episode.item.episode_number,
                "end_date": episode.end_date,
            }
            for season in self._seasons.all()
            if hasattr(season, "episodes") and season.item.season_number != 0
            for episode in season.episodes.all()
            if episode.end_date is not None
        ]

        if not watched_episodes:
            return ""

        latest_episode = max(
            watched_episodes,
            key=lambda x: (x["end_date"], x["season"], x["episode"]),
        )

        return f"S{latest_episode['season']:02d}E{latest_episode['episode']:02d}"

    @property
    def progressed_at(self):
        """Return the date when the last episode was watched."""
        dates = [
            season.progressed_at
            for season in self._seasons.all()
            if season.progressed_at and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    @property
    def start_date(self):
        """Return the date of the first episode watched."""
        dates = [
            season.start_date
            for season in self._seasons.all()
            if season.start_date and season.item.season_number != 0
        ]
        return min(dates) if dates else None

    @property
    def end_date(self):
        """Return the date of the last episode watched."""
        dates = [
            season.end_date
            for season in self._seasons.all()
            if season.end_date and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    def _completed(self):
        """Create remaining seasons and episodes for the series."""
        series_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        max_progress = series_metadata["max_progress"]

        if not max_progress or self.progress > max_progress:
            return

        seasons_to_create = []
        seasons_to_update = []
        episodes_to_create = []
        current_date = timezone.localdate()

        season_numbers = [
            season["season_number"]
            for season in series_metadata["related"]["seasons"]
            if season["season_number"] != 0
        ]
        series_with_seasons_metadata = providers.services.get_media_metadata(
            self.with_seasons_metadata_type,
            self.item.media_id,
            self.item.source,
            season_numbers,
        )
        for season_number in season_numbers:
            season_metadata = series_with_seasons_metadata[f"season/{season_number}"]

            item, _ = Item.objects.update_or_create(
                media_id=self.item.media_id,
                source=self.item.source,
                media_type=self.season_media_type,
                season_number=season_number,
                defaults={
                    **self._item_title_defaults(),
                    "image": season_metadata["image"],
                },
            )
            try:
                season_instance = self.season_model.objects.get(
                    item=item,
                    user=self.user,
                )
                target_status = season_instance.get_completion_status(
                    season_metadata,
                    unreleased_only_status=Status.PLANNING.value,
                    current_date=current_date,
                )

                if season_instance.status != target_status:
                    season_instance.status = target_status
                    seasons_to_update.append(season_instance)

            except self.season_model.DoesNotExist:
                season_instance = self.season_model(
                    item=item,
                    score=None,
                    notes="",
                    **{self.season_parent_field: self},
                    user=self.user,
                )
                target_status = season_instance.get_completion_status(
                    season_metadata,
                    unreleased_only_status=Status.PLANNING.value,
                    current_date=current_date,
                )
                season_instance.status = target_status
                seasons_to_create.append(
                    season_instance,
                )

        bulk_create_with_history(seasons_to_create, self.season_model)
        bulk_update_with_history(seasons_to_update, self.season_model, ["status"])

        for season_instance in seasons_to_create + seasons_to_update:
            season_metadata = series_with_seasons_metadata[
                f"season/{season_instance.item.season_number}"
            ]
            episodes_to_create.extend(
                season_instance.get_remaining_eps(
                    season_metadata,
                    current_date=current_date,
                ),
            )
        bulk_create_with_history(episodes_to_create, self.episode_model)

        if episodes_to_create:
            created_episodes_count = len(episodes_to_create)
            episode_label = "episode" if created_episodes_count == 1 else "episodes"
            self.create_user_message(
                f"had {created_episodes_count} released {episode_label} marked "
                "as watched automatically.",
                level=UserMessageLevel.INFO,
            )

        new_status = recompute_series_status(self)
        if new_status is not None and new_status != Status.COMPLETED.value:
            self.create_user_message(
                "was left in progress because unreleased episodes or seasons remain.",
                level=UserMessageLevel.WARNING,
            )

    def _start_planning_season(self):
        """Create the earliest season as a Planning placeholder for the watchlist."""
        series_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        related_seasons = [
            season
            for season in series_metadata.get("related", {}).get("seasons", [])
            if season["season_number"] != 0
        ]
        if not related_seasons:
            return

        season_data = min(related_seasons, key=lambda season: season["season_number"])

        item, _ = Item.objects.update_or_create(
            media_id=self.item.media_id,
            source=self.item.source,
            media_type=self.season_media_type,
            season_number=season_data["season_number"],
            defaults={
                **self._item_title_defaults(),
                "image": season_data.get("image", ""),
            },
        )
        season = self.season_model(
            item=item,
            user=self.user,
            **{self.season_parent_field: self},
            status=Status.PLANNING.value,
        )
        bulk_create_with_history([season], self.season_model)

    def _mark_in_progress_seasons_as_dropped(self):
        """Mark all in-progress seasons as dropped."""
        in_progress_seasons = list(
            self._seasons.filter(status=Status.IN_PROGRESS.value),
        )

        for season in in_progress_seasons:
            season.status = Status.DROPPED.value

        if in_progress_seasons:
            bulk_update_with_history(
                in_progress_seasons,
                self.season_model,
                fields=["status"],
            )

    def _start_next_available_season(
        self,
        min_season_number=0,
    ):
        """Find the next available season to watch and set it to in-progress."""
        min_season_number = int(min_season_number or 0)
        current_date = timezone.localdate()
        existing_seasons = {
            season.item.season_number: season
            for season in self._seasons.filter(
                item__season_number__gt=min_season_number,
            ).order_by("item__season_number")
        }
        series_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        related_seasons = series_metadata.get("related", {}).get("seasons", [])

        season_started = False
        started_season_number = None

        for season_data in related_seasons:
            season_number = season_data["season_number"]
            if season_number <= min_season_number:
                continue

            next_unwatched_season = existing_seasons.get(season_number)
            if (
                next_unwatched_season
                and next_unwatched_season.status == Status.COMPLETED.value
            ):
                continue

            if not app.helpers.is_released_date(
                season_data.get("first_air_date"),
                current_date,
            ):
                # Only plan a season the provider already knows about: an
                # announced season without air date or poster is a stub.
                if next_unwatched_season is None and _has_planning_metadata(
                    season_data,
                ):
                    item, _ = Item.objects.update_or_create(
                        media_id=self.item.media_id,
                        source=self.item.source,
                        media_type=self.season_media_type,
                        season_number=season_number,
                        defaults={
                            **self._item_title_defaults(),
                            "image": season_data.get("image", ""),
                        },
                    )
                    planning_season = self.season_model(
                        item=item,
                        user=self.user,
                        **{self.season_parent_field: self},
                        status=Status.PLANNING.value,
                    )
                    bulk_create_with_history([planning_season], self.season_model)
                break

            if next_unwatched_season is None:
                item, _ = Item.objects.update_or_create(
                    media_id=self.item.media_id,
                    source=self.item.source,
                    media_type=self.season_media_type,
                    season_number=season_number,
                    defaults={
                        **self._item_title_defaults(),
                        "image": season_data["image"],
                    },
                )

                next_unwatched_season = self.season_model(
                    item=item,
                    user=self.user,
                    **{self.season_parent_field: self},
                    status=Status.IN_PROGRESS.value,
                )
                bulk_create_with_history([next_unwatched_season], self.season_model)
                season_started = True
                started_season_number = season_number
                break

            if next_unwatched_season.status != Status.IN_PROGRESS.value:
                next_unwatched_season.status = Status.IN_PROGRESS.value
                bulk_update_with_history(
                    [next_unwatched_season],
                    self.season_model,
                    fields=["status"],
                )
                season_started = True
                started_season_number = season_number
            else:
                season_started = True
            break

        if season_started and self.status != Status.IN_PROGRESS.value:
            self.status = Status.IN_PROGRESS.value
            bulk_update_with_history(
                [self],
                type(self),
                fields=["status"],
            )

        if started_season_number is not None:
            self.create_user_message(
                f"Season {started_season_number} was marked as in progress "
                "automatically.",
                level=UserMessageLevel.INFO,
            )

        return season_started

    def _handle_completed_season(
        self,
        completed_season_number,
    ):
        """Start the next season, or recompute status if no seasons remain."""
        if self._start_next_available_season(
            completed_season_number,
        ):
            return

        new_status = recompute_series_status(self)
        if new_status == Status.COMPLETED.value:
            self.create_user_message(
                "was marked as completed automatically.",
                level=UserMessageLevel.SUCCESS,
            )
        elif new_status == Status.IN_PROGRESS.value:
            self.create_user_message(
                "remains in progress because another season is still "
                "pending or has not aired yet.",
                level=UserMessageLevel.INFO,
            )


class SeasonMixin:
    """Behavior shared by Season and AnimeSeason, see SeriesMixin."""

    # ForeignKey from the season to its series.
    series_field = None
    episode_media_type = None
    # Whether episode items copy the season's English title.
    copies_title_en = False
    # Set when an episode label was skipped because its metadata is not
    # cached (see _season_metadata); the card then loads it after render.
    metadata_pending = False

    @property
    def series(self):
        """Return the series this season belongs to."""
        return getattr(self, self.series_field)

    @series.setter
    def series(self, value):
        setattr(self, self.series_field, value)

    @property
    def series_id(self):
        """Return the primary key of the series this season belongs to."""
        return getattr(self, f"{self.series_field}_id")

    @property
    def episode_model(self):
        """Return the episode model of this season type."""
        return self._meta.get_field("episodes").related_model

    def _item_title_defaults(self):
        return _child_item_title_defaults(self.item, copy_title_en=self.copies_title_en)

    def get_parent_series(self):
        """Return the series of this season, creating it if needed."""
        raise NotImplementedError

    def _episode_image(self, episode):
        """Return the image URL for an episode from the season metadata."""
        raise NotImplementedError

    def __str__(self):
        """Return the title of the media and season number."""
        return f"{self.item.title} S{self.item.season_number}"

    def _save_and_sync_status(self, *args, **kwargs):
        """Save the season, then complete it or roll status up to the series."""
        # if the series is not set
        if self.series_id is None:
            self.series = self.get_parent_series()

        if self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

        super(Media, self).save(*args, **kwargs)

        if self.tracker.has_changed("status"):
            if self.status == Status.COMPLETED.value:
                season_metadata = providers.services.get_media_metadata(
                    self.item.media_type,
                    self.item.media_id,
                    self.item.source,
                    [self.item.season_number],
                )
                current_date = timezone.localdate()
                target_status = self.get_completion_status(
                    season_metadata,
                    unreleased_only_status=Status.IN_PROGRESS.value,
                    current_date=current_date,
                )
                episodes_to_create = self.get_remaining_eps(
                    season_metadata,
                    current_date=current_date,
                )
                if episodes_to_create:
                    bulk_create_with_history(
                        episodes_to_create,
                        self.episode_model,
                    )
                    created_episodes_count = len(episodes_to_create)
                    episode_label = (
                        "episode" if created_episodes_count == 1 else "episodes"
                    )
                    self.create_user_message(
                        f"had {created_episodes_count} released {episode_label} "
                        "marked as watched automatically.",
                        level=UserMessageLevel.INFO,
                    )

                if target_status == Status.COMPLETED.value:
                    self.series._handle_completed_season(
                        self.item.season_number,
                    )
                else:
                    self.status = target_status
                    bulk_update_with_history(
                        [self],
                        type(self),
                        fields=["status"],
                    )
                    self.create_user_message(
                        "was left in progress because unreleased episodes remain.",
                        level=UserMessageLevel.WARNING,
                    )
                    recompute_series_status(self.series)

            else:
                recompute_series_status(self.series)

            self.item.fetch_releases(delay=True)

    def _get_latest_watched_episode_number(self):
        """Return the highest watched episode number for the season."""
        if self.pk is None:
            return 0

        latest_watched_ep_num = self.episode_model.objects.filter(
            related_season=self
        ).aggregate(
            latest_watched_ep_num=Max("item__episode_number"),
        )["latest_watched_ep_num"]

        return latest_watched_ep_num or 0

    @property
    def is_rewatching(self):
        """Return True if a higher-numbered episode already has watch history.

        `progress` follows whichever episode was watched most recently, so
        rewatching an earlier episode reports a low number again even
        though later episodes were already seen in a prior pass - this
        flags that case so callers can show a "Rewatching" indicator
        instead of implying the season has barely been started.
        """
        return (
            self.status == Status.IN_PROGRESS.value
            and self._get_latest_watched_episode_number() > self.progress
        )

    def _all_episodes_have_been_watched(self, max_progress):
        """Return True if every known episode has at least one watch record."""
        watched_episode_numbers = set(
            self.episodes.values_list("item__episode_number", flat=True),
        )
        return len(watched_episode_numbers) >= max_progress

    def get_completion_status(
        self,
        season_metadata,
        unreleased_only_status,
        current_date,
    ):
        """Return the season status after completing all already released episodes."""
        latest_watched_ep_num = self._get_latest_watched_episode_number()
        released_remaining_exists = False
        unreleased_remaining_exists = False

        for episode in season_metadata["episodes"]:
            if episode["episode_number"] <= latest_watched_ep_num:
                continue

            if app.helpers.is_released_date(episode.get("air_date"), current_date):
                released_remaining_exists = True
            else:
                unreleased_remaining_exists = True

        if not unreleased_remaining_exists:
            return Status.COMPLETED.value

        if latest_watched_ep_num > 0 or released_remaining_exists:
            return Status.IN_PROGRESS.value

        return unreleased_only_status

    @property
    def progress(self):
        """Return the current episode number of the season."""
        episodes = self.episodes.all()
        if not episodes:
            return 0

        if self.status == Status.IN_PROGRESS.value:
            # Sort by most recently watched, then by episode number
            sorted_episodes = sorted(
                episodes,
                key=lambda e: (
                    e.end_date is not None,
                    e.end_date.timestamp() if e.end_date else 0,
                    e.item.episode_number,
                ),
                reverse=True,
            )
        else:
            # Default sorting by episode_number
            sorted_episodes = sorted(
                episodes,
                key=lambda e: -e.item.episode_number,
            )

        return sorted_episodes[0].item.episode_number

    @property
    def progressed_at(self):
        """Return the date when the last episode was watched."""
        dates = [
            episode.end_date
            for episode in self.episodes.all()
            if episode.end_date is not None
        ]
        return max(dates) if dates else None

    @property
    def last_watched_episode(self):
        """Return the most recently watched episode.

        Distinct from `progress`, which - once the season is Completed -
        reports the highest known episode number rather than which one was
        actually watched last, so it stays put through a partial rewatch.
        """
        watched_episodes = [
            episode for episode in self.episodes.all() if episode.end_date is not None
        ]
        if not watched_episodes:
            return None
        return max(
            watched_episodes,
            key=lambda episode: episode.end_date,
        )

    @property
    def last_watched_episode_number(self):
        """Return the episode number of the most recently watched episode."""
        episode = self.last_watched_episode
        return episode.item.episode_number if episode else None

    @property
    def last_watched_episode_title(self):
        """Return the real title of the most recently watched episode."""
        return self._episode_title_for(self.last_watched_episode)

    def _episode_title_for(self, episode):
        """Return the real title of the given episode.

        The episode's own Item.title always mirrors the season/show title
        (see get_episode_item), so the per-episode name has to come from the
        provider's season metadata instead. Failures here are non-fatal -
        this only feeds a "nice to have" label, not core functionality.
        """
        if episode is None:
            return None
        season_metadata = self._season_metadata(episode.item.episode_number)
        for ep in season_metadata.get("episodes", []):
            if ep["episode_number"] == episode.item.episode_number:
                return ep.get("name") or ep.get("title")
        return None

    def _season_metadata(self, episode_number=None):
        """Return the provider's (cached) season metadata, or {} on failure.

        Under providers.services.cache_only() a cache miss also returns {}
        and sets metadata_pending, so the page can load the label later.
        """
        try:
            return providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )
        except providers.services.MetadataNotCachedError:
            self.metadata_pending = True
            return {}
        except (
            requests.exceptions.RequestException,
            providers.services.ProviderAPIError,
        ):
            logger.warning(
                "Failed to fetch season metadata for %s S%sE%s",
                self.item.title,
                self.item.season_number,
                episode_number,
                exc_info=True,
            )
            return {}

    @cached_property
    def next_episode(self):
        """Return {"number", "title"} of the episode after the current one.

        Shown on the Home "Continue" card. Uses the first episode in the
        provider's list after the current progress, so gaps in numbering
        are handled. None when the season is not in progress, the provider
        lists no further episode, or the metadata cannot be loaded.
        """
        if self.status != Status.IN_PROGRESS.value:
            return None
        current = self.progress
        upcoming = sorted(
            (
                ep
                for ep in self._season_metadata().get("episodes", [])
                if ep.get("episode_number") is not None
                and ep["episode_number"] > current
            ),
            key=lambda ep: ep["episode_number"],
        )
        if not upcoming:
            return None
        episode = upcoming[0]
        return {
            "number": episode["episode_number"],
            "title": episode.get("name") or episode.get("title") or None,
        }

    @property
    def start_date(self):
        """Return the date of the first episode watched."""
        dates = [
            episode.end_date
            for episode in self.episodes.all()
            if episode.end_date is not None
        ]
        return min(dates) if dates else None

    @property
    def end_date(self):
        """Return the date of the last episode watched."""
        dates = [
            episode.end_date
            for episode in self.episodes.all()
            if episode.end_date is not None
        ]
        return max(dates) if dates else None

    def increase_progress(self):
        """Watch the next episode of the season."""
        season_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
            [self.item.season_number],
        )
        episodes = season_metadata["episodes"]

        if self.progress == 0:
            # start watching from the first episode
            next_episode_number = episodes[0]["episode_number"]
        else:
            next_episode_number = app.helpers.find_next_episode(
                self.progress,
                episodes,
            )

        now = timezone.now().replace(second=0, microsecond=0)

        if next_episode_number:
            self.watch(next_episode_number, now)
        else:
            logger.info("No more episodes to watch.")

    def watch(self, episode_number, end_date):
        """Create or add a repeat to an episode of the season."""
        item = self.get_episode_item(episode_number)

        episode = self.episode_model.objects.create(
            related_season=self,
            item=item,
            end_date=end_date,
        )
        logger.info(
            "%s created successfully.",
            episode,
        )

    def decrease_progress(self):
        """Unwatch the current episode of the season."""
        self.unwatch(self.progress)

    def unwatch(self, episode_number):
        """Unwatch the episode instance."""
        item = self.get_episode_item(episode_number)

        episodes = self.episode_model.objects.filter(
            related_season=self,
            item=item,
        ).order_by("-end_date")

        episode = episodes.first()

        if episode is None:
            logger.warning(
                "Episode %s does not exist.",
                self.item,
            )
            return

        # Get count before deletion for logging
        remaining_count = episodes.count() - 1

        episode.delete()
        logger.info(
            "Deleted %s S%02dE%02d (%d remaining instances)",
            self.item.title,
            self.item.season_number,
            episode_number,
            remaining_count,
        )

    def get_remaining_eps(
        self,
        season_metadata,
        current_date,
    ):
        """Return episodes needed to complete a season."""
        latest_watched_ep_num = self._get_latest_watched_episode_number()
        episodes_to_create = []

        # Calculate current time once before the loop
        now = timezone.now().replace(second=0, microsecond=0)

        # Create Episode objects for the remaining episodes
        for episode in reversed(season_metadata["episodes"]):
            if episode["episode_number"] <= latest_watched_ep_num:
                break

            if not app.helpers.is_released_date(
                episode.get("air_date"),
                current_date,
            ):
                continue

            item = self.get_episode_item(episode["episode_number"], season_metadata)

            # Resolve end_date based on user preference
            end_date = self.user.resolve_watch_date(now, episode.get("air_date"))

            episode_db = self.episode_model(
                related_season=self,
                item=item,
                end_date=end_date,
            )
            episodes_to_create.append(episode_db)

        return episodes_to_create

    def get_episode_item(self, episode_number, season_metadata=None):
        """Get the episode item instance, create it if it doesn't exist."""
        if not season_metadata:
            season_metadata = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )

        image = settings.IMG_NONE
        for episode in season_metadata["episodes"]:
            if episode["episode_number"] == int(episode_number):
                image = self._episode_image(episode)
                break

        item, _ = Item.objects.update_or_create(
            media_id=self.item.media_id,
            source=self.item.source,
            media_type=self.episode_media_type,
            season_number=self.item.season_number,
            episode_number=episode_number,
            defaults={
                **self._item_title_defaults(),
                "image": image,
            },
        )

        return item


class EpisodeMixin:
    """Behavior shared by Episode and AnimeEpisode, see SeriesMixin."""

    # get_media_metadata() type that returns several seasons with episodes.
    with_seasons_metadata_type = None

    def __str__(self):
        """Return the season and episode number."""
        return self.item.__str__()

    def save(self, *args, **kwargs):
        """Save the episode instance."""
        super().save(*args, **kwargs)

        season_number = self.item.season_number
        series_with_seasons_metadata = providers.services.get_media_metadata(
            self.with_seasons_metadata_type,
            self.item.media_id,
            self.item.source,
            [season_number],
        )
        season_metadata = series_with_seasons_metadata[f"season/{season_number}"]
        max_progress = len(season_metadata["episodes"])

        # clear prefetch cache to get the updated episodes
        self.related_season.refresh_from_db()

        # Completion must be driven by whether every known episode has now
        # been watched, not by whether *this* save happened to be of the
        # highest-numbered episode - episodes can be watched out of order
        # (e.g. gaps backfilled later), and a save of the finale is only one
        # of the ways the set of watched episodes can become complete.
        all_watched = self.related_season._all_episodes_have_been_watched(max_progress)
        season_just_completed = False
        if all_watched:
            if self.related_season.status != Status.COMPLETED.value:
                self.related_season.status = Status.COMPLETED.value
                bulk_update_with_history(
                    [self.related_season],
                    type(self.related_season),
                    fields=["status"],
                )
                season_just_completed = True
                self.related_season.create_user_message(
                    "was marked as completed automatically.",
                    level=UserMessageLevel.SUCCESS,
                )

        elif self.related_season.status != Status.IN_PROGRESS.value:
            self.related_season.status = Status.IN_PROGRESS.value
            bulk_update_with_history(
                [self.related_season],
                type(self.related_season),
                fields=["status"],
            )

        if season_just_completed:
            self.related_season.series._handle_completed_season(season_number)
        elif not all_watched:
            recompute_series_status(self.related_season.series)

    def delete(self, *args, **kwargs):
        """Delete the episode instance and update parent statuses if needed."""
        season = self.related_season
        series = season.series
        deleted_episode_number = self.item.episode_number

        super().delete(*args, **kwargs)

        self._update_parent_statuses_after_delete(
            season, series, deleted_episode_number
        )

    def _update_parent_statuses_after_delete(
        self, season, series, deleted_episode_number
    ):
        """Move completed parents back to in progress after unwatching progress."""
        season.refresh_from_db()
        series.refresh_from_db()

        if (
            season.status == Status.COMPLETED.value
            and season.progress < deleted_episode_number
        ):
            season.status = Status.IN_PROGRESS.value
            bulk_update_with_history(
                [season],
                type(self.related_season),
                fields=["status"],
                default_user=season.user,
            )

        recompute_series_status(series)


class TV(SeriesMixin, Media):
    """Model for TV shows."""

    seasons_related_name = "seasons"
    season_parent_field = "related_tv"
    season_media_type = MediaTypes.SEASON.value
    with_seasons_metadata_type = "tv_with_seasons"
    copies_title_en = True

    tracker = FieldTracker()

    class Meta:
        """Meta options for the model."""

        ordering = ["user", "item"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "item"],
                name="%(app_label)s_%(class)s_unique_item_user",
            ),
        ]

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        self._save_and_sync_seasons(*args, **kwargs)


class Season(SeasonMixin, Media):
    """Model for seasons of TV shows."""

    series_field = "related_tv"
    episode_media_type = MediaTypes.EPISODE.value
    copies_title_en = True

    related_tv = models.ForeignKey(
        TV,
        on_delete=models.CASCADE,
        related_name="seasons",
    )

    tracker = FieldTracker()

    class Meta:
        """Limit the uniqueness of seasons.

        Only one season per media can have the same season number.
        """

        constraints = [
            models.UniqueConstraint(
                fields=["related_tv", "item"],
                name="%(app_label)s_season_unique_tv_item",
            ),
        ]

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        self._save_and_sync_status(*args, **kwargs)

    def get_tv(self):
        """Get related TV instance for a season and create it if it doesn't exist."""
        try:
            tv = TV.objects.get(
                item__media_id=self.item.media_id,
                item__media_type=MediaTypes.TV.value,
                item__season_number=None,
                item__source=self.item.source,
                user=self.user,
            )
        except TV.DoesNotExist:
            tv_metadata = providers.services.get_media_metadata(
                MediaTypes.TV.value,
                self.item.media_id,
                self.item.source,
            )

            # creating tv with multiple seasons from a completed season
            if (
                self.status == Status.COMPLETED.value
                and tv_metadata["details"]["seasons"] > 1
            ):
                status = Status.IN_PROGRESS.value
            else:
                status = self.status

            item, _ = Item.objects.update_or_create(
                media_id=self.item.media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                defaults={
                    "title": tv_metadata["title"],
                    "title_en": tv_metadata.get("title_en", ""),
                    "image": tv_metadata["image"],
                },
            )

            tv = TV(
                item=item,
                score=None,
                status=status,
                notes="",
                user=self.user,
            )

            # save_base to avoid custom save method
            TV.save_base(tv)

            logger.info("%s did not exist, it was created successfully.", tv)

        return tv

    def get_parent_series(self):
        """Return the TV show of this season, creating it if needed."""
        return self.get_tv()

    def _episode_image(self, episode):
        """Return the TMDB still, or the image of a manual episode."""
        if episode.get("still_path"):
            return f"https://image.tmdb.org/t/p/original{episode['still_path']}"
        if "image" in episode:
            # for manual seasons
            return episode["image"]
        return settings.IMG_NONE


class Episode(EpisodeMixin, models.Model):
    """Model for episodes of a season."""

    with_seasons_metadata_type = "tv_with_seasons"

    history = HistoricalRecords(
        cascade_delete_history=True,
        excluded_fields=["item", "related_season", "created_at"],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    related_season = models.ForeignKey(
        Season,
        on_delete=models.CASCADE,
        related_name="episodes",
    )
    end_date = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options for the model."""

        ordering = [
            "related_season",
            "item__episode_number",
            "-end_date",
            "-created_at",
        ]


class AnimeSeries(SeriesMixin, Media):
    """Model for TVDB-backed anime series."""

    seasons_related_name = "anime_seasons"
    season_parent_field = "related_series"
    season_media_type = MediaTypes.ANIME_SEASON.value
    with_seasons_metadata_type = "anime_series_with_seasons"

    tracker = FieldTracker()

    class Meta:
        """Meta options for the model."""

        ordering = ["user", "item"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "item"],
                name="%(app_label)s_%(class)s_unique_item_user",
            ),
        ]

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        self._save_and_sync_seasons(*args, **kwargs)


class AnimeSeason(SeasonMixin, Media):
    """Model for seasons of TVDB-backed anime series."""

    series_field = "related_series"
    episode_media_type = MediaTypes.ANIME_EPISODE.value

    related_series = models.ForeignKey(
        AnimeSeries,
        on_delete=models.CASCADE,
        related_name="anime_seasons",
    )

    tracker = FieldTracker()

    class Meta:
        """Limit the uniqueness of anime seasons.

        Only one season per anime series can have the same season number.
        """

        constraints = [
            models.UniqueConstraint(
                fields=["related_series", "item"],
                name="%(app_label)s_animeseason_unique_series_item",
            ),
        ]

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        self._save_and_sync_status(*args, **kwargs)

    def get_series(self):
        """Get related AnimeSeries instance, creating it if it doesn't exist."""
        try:
            series = AnimeSeries.objects.get(
                item__media_id=self.item.media_id,
                item__media_type=MediaTypes.ANIME_SERIES.value,
                item__season_number=None,
                item__source=self.item.source,
                user=self.user,
            )
        except AnimeSeries.DoesNotExist:
            series_metadata = providers.services.get_media_metadata(
                MediaTypes.ANIME_SERIES.value,
                self.item.media_id,
                self.item.source,
            )

            # creating series with multiple seasons from a completed season
            if (
                self.status == Status.COMPLETED.value
                and len(series_metadata["related"]["seasons"]) > 1
            ):
                status = Status.IN_PROGRESS.value
            else:
                status = self.status

            item, _ = Item.objects.update_or_create(
                media_id=self.item.media_id,
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SERIES.value,
                defaults={
                    "title": series_metadata["title"],
                    "image": series_metadata["image"],
                },
            )

            series = AnimeSeries(
                item=item,
                score=None,
                status=status,
                notes="",
                user=self.user,
            )

            # save_base to avoid custom save method
            AnimeSeries.save_base(series)

            logger.info("%s did not exist, it was created successfully.", series)

        return series

    def get_parent_series(self):
        """Return the anime series of this season, creating it if needed."""
        return self.get_series()

    def _episode_image(self, episode):
        """Return the TVDB episode image."""
        return episode.get("image") or settings.IMG_NONE


class AnimeEpisode(EpisodeMixin, models.Model):
    """Model for episodes of an anime season."""

    with_seasons_metadata_type = "anime_series_with_seasons"

    history = HistoricalRecords(
        cascade_delete_history=True,
        excluded_fields=["item", "related_season", "created_at"],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    related_season = models.ForeignKey(
        AnimeSeason,
        on_delete=models.CASCADE,
        related_name="episodes",
    )
    end_date = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options for the model."""

        ordering = [
            "related_season",
            "item__episode_number",
            "-end_date",
            "-created_at",
        ]
