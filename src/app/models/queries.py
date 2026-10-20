"""Cross-media-type queries: MediaManager and BasicMedia, its entry point."""

from django.apps import apps
from django.db import models
from django.db.models import (
    Count,
    F,
    Prefetch,
    Window,
)
from django.db.models.functions import RowNumber
from django.utils import timezone

import app
import events
import users
from app import providers
from app.models.choices import (
    EPISODE_MEDIA_TYPES,
    MEDIA_TYPES_WITH_COMPUTED_DATES,
    SEASON_MEDIA_TYPES,
    MediaTypes,
)
from app.models.items import Item
from app.models.media import Media
from app.models.series import AnimeEpisode, AnimeSeason, Episode, Season


class RecentlyWatchedEpisodeEntry:
    """Wraps a Season/AnimeSeason instance to represent one watched episode.

    get_media_list dedupes to a single row per season, so a season with
    several episodes watched in one sitting would otherwise only ever
    surface its single most-recently-watched episode in "recently watched".
    This wraps that same season instance once per watched episode, so each
    watch shows up as its own card, while delegating everything that's
    still season-level (progress bar, rewatching flag, next event, track/
    lists/history actions) to the wrapped season.
    """

    def __init__(self, media, episode, *, is_repeat=False):
        """Store the wrapped season and the episode this entry represents.

        is_repeat marks a play of an episode that was already watched
        before, which the cards show as a rewatch.
        """
        self._media = media
        self._episode = episode
        self._is_repeat = is_repeat

    def __getattr__(self, name):
        """Delegate any attribute not overridden here to the wrapped season."""
        return getattr(self._media, name)

    @property
    def last_watched_episode(self):
        """Return the episode this entry represents."""
        return self._episode

    @property
    def last_watched_episode_number(self):
        """Return the episode number of the episode this entry represents."""
        return self._episode.item.episode_number

    @property
    def last_watched_episode_title(self):
        """Return the real title of the episode this entry represents."""
        return self._media._episode_title_for(self._episode)

    @property
    def is_rewatching(self):
        """Return True if this play repeats an episode watched before.

        The season-level flag only covers an In Progress season that was
        already watched further, so a rewatch of a Completed season never
        showed. A card stands for one play, so it asks about that play.
        """
        return self._is_repeat

    @property
    def progressed_at(self):
        """Return the watch date of the episode this entry represents."""
        return self._episode.end_date

    @property
    def end_date(self):
        """Return the watch date of the episode this entry represents."""
        return self._episode.end_date


class MediaManager(models.Manager):
    """Custom manager for media models."""

    def get_historical_models(self):
        """Return historical model names for media types with a registered model."""
        return [
            f"historical{media_type}"
            for media_type in MediaTypes.values
            if app.helpers.model_exists("app", f"historical{media_type}")
        ]

    def get_media_list(self, user, media_type, status_filter, sort_filter, search=None):
        """Get media list based on filters, sorting and search."""
        model = apps.get_model(app_label="app", model_name=media_type)
        queryset = model.objects.filter(user=user.id)

        if status_filter != users.models.MediaStatusChoices.ALL:
            queryset = queryset.filter(status=status_filter)

        if media_type in SEASON_MEDIA_TYPES and user.hide_specials:
            queryset = queryset.exclude(item__season_number=0)

        if search:
            queryset = queryset.filter(item__title__icontains=search)

        # end_date (not created_at) is what "most current repeat" actually
        # means. These agree for live usage - repeats are created one at a
        # time, in the order they're watched - but can diverge for
        # bulk-imported data, where a whole batch of repeat rows for one
        # item lands with near-identical created_at values in an order
        # unrelated to their real end_date chronology. NULLs (still in
        # progress, no end_date yet) sort first - an active rewatch is more
        # "current" than any past completed one. created_at is a secondary
        # tiebreaker for rows that share the same end_date.
        #
        # TV/Season/AnimeSeries/AnimeSeason have no real end_date column
        # (see MEDIA_TYPES_WITH_COMPUTED_DATES) - keep the created_at-only
        # ordering for those.
        if media_type in MEDIA_TYPES_WITH_COMPUTED_DATES:
            row_number_order_by = [F("created_at").desc()]
        else:
            row_number_order_by = [
                F("end_date").desc(nulls_first=True),
                F("created_at").desc(),
            ]

        queryset = queryset.annotate(
            repeats=Window(
                expression=Count("id"),
                partition_by=[F("item")],
            ),
            row_number=Window(
                expression=RowNumber(),
                partition_by=[F("item")],
                order_by=row_number_order_by,
            ),
        ).filter(row_number=1)

        queryset = queryset.select_related("item")
        queryset = self._apply_prefetch_related(queryset, media_type)

        if sort_filter:
            return self._sort_media_list(queryset, sort_filter, media_type)
        return queryset

    def _apply_prefetch_related(self, queryset, media_type):
        """Apply appropriate prefetch_related based on media type."""
        # Apply media-specific prefetches
        if media_type == MediaTypes.TV.value:
            return queryset.prefetch_related(
                Prefetch(
                    "seasons",
                    queryset=Season.objects.select_related("item"),
                ),
                Prefetch(
                    "seasons__episodes",
                    queryset=Episode.objects.select_related("item"),
                ),
            )

        if media_type == MediaTypes.ANIME_SERIES.value:
            return queryset.prefetch_related(
                Prefetch(
                    "anime_seasons",
                    queryset=AnimeSeason.objects.select_related("item"),
                ),
                Prefetch(
                    "anime_seasons__episodes",
                    queryset=AnimeEpisode.objects.select_related("item"),
                ),
            )

        base_queryset = queryset.prefetch_related(
            Prefetch(
                "item__event_set",
                queryset=events.models.Event.objects.all(),
                to_attr="prefetched_events",
            ),
        )

        if media_type == MediaTypes.SEASON.value:
            return base_queryset.prefetch_related(
                Prefetch(
                    "episodes",
                    queryset=Episode.objects.select_related("item"),
                ),
            )

        if media_type == MediaTypes.ANIME_SEASON.value:
            return base_queryset.prefetch_related(
                Prefetch(
                    "episodes",
                    queryset=AnimeEpisode.objects.select_related("item"),
                ),
            )

        return base_queryset

    def _sort_media_list(self, queryset, sort_filter, media_type=None):
        """Sort media list using SQL sorting with annotations for calculated fields."""
        if media_type == MediaTypes.TV.value:
            return self._sort_tv_media_list(queryset, sort_filter)
        if media_type == MediaTypes.SEASON.value:
            return self._sort_season_media_list(queryset, sort_filter)
        if media_type == MediaTypes.ANIME_SERIES.value:
            return self._sort_animeseries_media_list(queryset, sort_filter)
        if media_type == MediaTypes.ANIME_SEASON.value:
            return self._sort_season_media_list(queryset, sort_filter)
        if media_type == MediaTypes.CONCERT.value and sort_filter == "end_date":
            return self._sort_concerts_by_end_date(queryset)

        return self._sort_generic_media_list(queryset, sort_filter)

    def _sort_concerts_by_end_date(self, queryset):
        """Upcoming concerts first (soonest first), then past ones (newest first).

        Planned concerts have no end_date yet, so the event's last day decides.
        """
        last_day = models.functions.Coalesce(
            "item__concert_event__end_date",
            "item__concert_event__date",
        )
        upcoming = models.Q(concert_last_day__gte=timezone.localdate())
        return queryset.annotate(
            concert_last_day=last_day,
            concert_upcoming=models.Case(
                models.When(upcoming, then=models.Value(0)),
                default=models.Value(1),
            ),
        ).order_by(
            "concert_upcoming",
            models.Case(models.When(upcoming, then="concert_last_day")).asc(
                nulls_last=True
            ),
            models.F("concert_last_day").desc(nulls_last=True),
            models.F("end_date").desc(nulls_last=True),
            models.functions.Lower("item__title"),
        )

    def _sort_tv_media_list(self, queryset, sort_filter):
        """Sort TV media list based on the sort criteria."""
        if sort_filter == "start_date":
            # Annotate with the minimum start_date from related seasons/episodes
            queryset = queryset.annotate(
                calculated_start_date=models.Min(
                    "seasons__episodes__end_date",
                    filter=models.Q(seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                models.F("calculated_start_date").asc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "end_date":
            # Annotate with the maximum end_date from related seasons/episodes
            queryset = queryset.annotate(
                calculated_end_date=models.Max(
                    "seasons__episodes__end_date",
                    filter=models.Q(seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                models.F("calculated_end_date").desc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "progress":
            # Annotate with the sum of episodes watched (excluding season 0)
            queryset = queryset.annotate(
                # Count episodes in regular seasons (season_number > 0)
                calculated_progress=models.Count(
                    "seasons__episodes",
                    filter=models.Q(seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                "-calculated_progress",
                models.functions.Lower("item__title"),
            )

        # Default to generic sorting
        return self._sort_generic_media_list(queryset, sort_filter)

    def _sort_season_media_list(self, queryset, sort_filter):
        """Sort Season media list based on the sort criteria."""
        if sort_filter == "start_date":
            # Annotate with the minimum end_date from related episodes
            queryset = queryset.annotate(
                calculated_start_date=models.Min("episodes__end_date"),
            )
            return queryset.order_by(
                models.F("calculated_start_date").asc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "end_date":
            # Annotate with the maximum end_date from related episodes
            queryset = queryset.annotate(
                calculated_end_date=models.Max("episodes__end_date"),
            )
            return queryset.order_by(
                models.F("calculated_end_date").desc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "progress":
            # Annotate with the maximum episode number
            queryset = queryset.annotate(
                calculated_progress=models.Max("episodes__item__episode_number"),
            )
            return queryset.order_by(
                "-calculated_progress",
                models.functions.Lower("item__title"),
            )

        # Default to generic sorting
        return self._sort_generic_media_list(queryset, sort_filter)

    def _sort_animeseries_media_list(self, queryset, sort_filter):
        """Sort AnimeSeries media list based on the sort criteria."""
        if sort_filter == "start_date":
            # Annotate with the minimum start_date from related seasons/episodes
            queryset = queryset.annotate(
                calculated_start_date=models.Min(
                    "anime_seasons__episodes__end_date",
                    filter=models.Q(anime_seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                models.F("calculated_start_date").asc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "end_date":
            # Annotate with the maximum end_date from related seasons/episodes
            queryset = queryset.annotate(
                calculated_end_date=models.Max(
                    "anime_seasons__episodes__end_date",
                    filter=models.Q(anime_seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                models.F("calculated_end_date").desc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        if sort_filter == "progress":
            # Annotate with the sum of episodes watched (excluding season 0)
            queryset = queryset.annotate(
                calculated_progress=models.Count(
                    "anime_seasons__episodes",
                    filter=models.Q(anime_seasons__item__season_number__gt=0),
                ),
            )
            return queryset.order_by(
                "-calculated_progress",
                models.functions.Lower("item__title"),
            )

        # Default to generic sorting
        return self._sort_generic_media_list(queryset, sort_filter)

    def _sort_generic_media_list(self, queryset, sort_filter):
        """Apply generic sorting logic for all media types."""
        # Handle sorting by date fields with special null handling
        if sort_filter in ("start_date", "end_date"):
            # For start_date, sort ascending (earliest first)
            if sort_filter == "start_date":
                return queryset.order_by(
                    models.F(sort_filter).asc(nulls_last=True),
                    models.functions.Lower("item__title"),
                )
            # For other date fields, sort descending (latest first)
            return queryset.order_by(
                models.F(sort_filter).desc(nulls_last=True),
                models.functions.Lower("item__title"),
            )

        # Handle sorting by Item fields
        item_fields = [f.name for f in Item._meta.fields]
        if sort_filter in item_fields:
            if sort_filter == "title":
                # Case-insensitive title sorting
                return queryset.order_by(models.functions.Lower("item__title"))
            # Default sorting for other Item fields
            return queryset.order_by(
                f"-item__{sort_filter}",
                models.functions.Lower("item__title"),
            )

        # Default sorting by media field
        return queryset.order_by(
            models.F(sort_filter).desc(nulls_last=True),
            models.functions.Lower("item__title"),
        )

    def get_home_status_flat(
        self,
        user,
        status,
        sort_by,
        items_limit,
        *,
        load_more=False,
        allowed_media_types=None,
        excluded_media_types=None,
    ):
        """Get a single flat, cross-media-type list for a home status.

        Used for In Progress and Planning - one combined list instead of a
        sub-section per media type, same flattening as get_recently_watched
        (which stays separate since it needs a different status filter,
        progress>0 filtering, and a fixed end_date-based sort instead of
        the user's chosen sort_by).
        """
        media_types = self._get_media_types_to_process(user, specific_media_type=None)
        if allowed_media_types is not None:
            media_types = [
                media_type
                for media_type in media_types
                if media_type in allowed_media_types
            ]
        if excluded_media_types is not None:
            media_types = [
                media_type
                for media_type in media_types
                if media_type not in excluded_media_types
            ]

        combined = []
        for media_type in media_types:
            media_list = self.get_media_list(
                user=user,
                media_type=media_type,
                status_filter=status,
                sort_filter=None,
            )
            if not media_list:
                continue

            self.annotate_max_progress(media_list, media_type)
            combined.extend(media_list)

        self._annotate_next_event(combined)
        sorted_list = self._sort_home_media(combined, sort_by)

        total_count = len(sorted_list)
        paginated_list = (
            sorted_list[items_limit:] if load_more else sorted_list[:items_limit]
        )

        return {
            "items": paginated_list,
            "total": total_count,
        }

    def get_recently_watched(
        self,
        user,
        items_limit,
        *,
        offset=0,
        excluded_media_types=None,
    ):
        """Return one page of recently_watched_entries as {items, total}."""
        combined = self.recently_watched_entries(
            user,
            excluded_media_types=excluded_media_types,
        )
        return {
            "items": combined[offset : offset + items_limit],
            "total": len(combined),
        }

    def recently_watched_entries(self, user, *, excluded_media_types=None):
        """Get a single flat, cross-media-type "recently watched" list.

        Unlike get_home_status_flat, this ignores status entirely (any
        status qualifies, filtered by progress>0 instead) and sorts by
        end_date descending (falling back to progressed_at/created_at for
        rows with no end_date yet, e.g. a partially-watched in-progress
        item) rather than the user's chosen sort_by.

        Episode-level expansion (see _expand_recently_watched_episodes)
        means this list can run into the thousands, so callers page it:
        get_recently_watched by a fixed offset window, the Timeline page
        by month (see app.timeline).
        """
        media_types = self._get_media_types_to_process(user, specific_media_type=None)
        if excluded_media_types is not None:
            media_types = [
                media_type
                for media_type in media_types
                if media_type not in excluded_media_types
            ]
        combined = []

        for media_type in media_types:
            media_list = self.get_media_list(
                user=user,
                media_type=media_type,
                status_filter=users.models.MediaStatusChoices.ALL,
                sort_filter=None,
            )
            # progressed_at can't be used here: on media types with no
            # episode-level override (Movie, Anime, Manga, Game, Book, Comic,
            # BoardGame) it's a MonitorField that defaults to "now" at
            # creation and is never None, even for an item that's only ever
            # sat on a watchlist untouched. progress is the reliable "was
            # this ever actually engaged with" signal across every media
            # type this method handles.
            media_list = [media for media in media_list if media.progress > 0]
            if not media_list:
                continue

            self.annotate_max_progress(media_list, media_type)

            if media_type in SEASON_MEDIA_TYPES:
                combined.extend(self._expand_recently_watched_episodes(media_list))
            else:
                combined.extend(media_list)

        self._annotate_next_event(combined)
        combined.sort(
            key=lambda media: (
                -timezone.datetime.timestamp(
                    media.end_date or media.progressed_at or media.created_at,
                ),
                media.item.title.lower(),
            ),
        )
        return combined

    def _expand_recently_watched_episodes(self, media_list):
        """Turn each season into one entry per watched episode.

        Without this, a season with several episodes watched in one
        sitting would collapse to a single row showing only the last one.
        A rewatch is a further Episode row for the same episode item, so
        every play but the first of an episode is marked as a repeat.
        """
        watched = [
            (
                media,
                [
                    episode
                    for episode in media.episodes.all()
                    if episode.end_date is not None
                ],
            )
            for media in media_list
        ]
        first_play = {}
        for _media, episodes in watched:
            for episode in episodes:
                first = first_play.get(episode.item_id)
                if first is None or (episode.end_date, episode.pk) < (
                    first.end_date,
                    first.pk,
                ):
                    first_play[episode.item_id] = episode

        expanded = []
        for media, episodes in watched:
            expanded.extend(
                RecentlyWatchedEpisodeEntry(
                    media,
                    episode,
                    is_repeat=first_play[episode.item_id] is not episode,
                )
                for episode in sorted(
                    episodes,
                    key=lambda episode: episode.end_date,
                    reverse=True,
                )
            )
        return expanded

    def _get_media_types_to_process(self, user, specific_media_type):
        """Determine which media types to process based on user settings."""
        if specific_media_type:
            return [specific_media_type]

        # Get active types excluding TV and anime series (shown via their seasons)
        excluded_types = {MediaTypes.TV.value, MediaTypes.ANIME_SERIES.value}
        return [
            media_type
            for media_type in user.get_active_media_types()
            if media_type not in excluded_types
        ]

    def _annotate_next_event(self, media_list):
        """Annotate next_event for media items."""
        current_time = timezone.now()

        for media in media_list:
            # Get future events sorted by datetime
            future_events = sorted(
                [
                    event
                    for event in getattr(media.item, "prefetched_events", [])
                    if event.datetime > current_time
                ],
                key=lambda e: e.datetime,
            )

            media.next_event = future_events[0] if future_events else None

    def _sort_home_media(self, media_list, sort_by):
        """Sort home media based on the selected sort criteria."""
        # Define primary sort functions based on sort_by
        primary_sort_functions = {
            users.models.HomeSortChoices.UPCOMING: lambda x: (
                x.next_event is None,
                x.next_event.datetime if x.next_event else None,
            ),
            users.models.HomeSortChoices.RECENT: lambda x: (
                -timezone.datetime.timestamp(
                    x.progressed_at if x.progressed_at is not None else x.created_at,
                )
            ),
            users.models.HomeSortChoices.COMPLETION: lambda x: (
                x.max_progress is None,
                -(
                    x.progress / x.max_progress * 100
                    if x.max_progress and x.max_progress > 0
                    else 0
                ),
            ),
            users.models.HomeSortChoices.EPISODES_LEFT: lambda x: (
                x.max_progress is None,
                (x.max_progress - x.progress if x.max_progress else 0),
            ),
            users.models.HomeSortChoices.TITLE: lambda x: x.item.title.lower(),
        }

        primary_sort_function = primary_sort_functions[sort_by]

        return sorted(
            media_list,
            key=lambda x: (
                primary_sort_function(x),
                -timezone.datetime.timestamp(
                    x.progressed_at if x.progressed_at is not None else x.created_at,
                ),
                x.item.title.lower(),
            ),
        )

    def annotate_max_progress(self, media_list, media_type):
        """Annotate max_progress for all media items."""
        current_datetime = timezone.now()

        if media_type == MediaTypes.MOVIE.value:
            for media in media_list:
                media.max_progress = 1
            return

        if media_type == MediaTypes.TV.value:
            self._annotate_tv_released_episodes(media_list, current_datetime)
            return

        if media_type == MediaTypes.ANIME_SEASON.value:
            self._annotate_animeseason_released_episodes(media_list, current_datetime)
            return

        # For other media types, calculate max_progress from events
        # Create a dictionary mapping item_id to max content_number
        max_progress_dict = {}

        item_ids = [media.item.id for media in media_list]

        # Fetch all relevant events in a single query
        events_data = events.models.Event.objects.filter(
            item_id__in=item_ids,
            datetime__lte=current_datetime,
        ).values("item_id", "content_number")

        # Process events to find max content number per item
        for event in events_data:
            item_id = event["item_id"]
            content_number = event["content_number"]
            if content_number is not None:
                current_max = max_progress_dict.get(item_id, 0)
                max_progress_dict[item_id] = max(current_max, content_number)

        for media in media_list:
            media.max_progress = max_progress_dict.get(media.item.id)

    def _annotate_tv_released_episodes(self, tv_list, current_datetime):
        """Annotate TV shows with the number of released episodes."""
        # Prefetch all relevant events in one query
        released_events = events.models.Event.objects.filter(
            item__media_id__in=[tv.item.media_id for tv in tv_list],
            item__source=tv_list[0].item.source if tv_list else None,
            item__media_type=MediaTypes.SEASON.value,
            item__season_number__gt=0,
            datetime__lte=current_datetime,
            content_number__isnull=False,
        ).select_related("item")

        # Create a dictionary to store max episode numbers per season per show
        released_episodes = {}

        for event in released_events:
            media_id = event.item.media_id
            season_number = event.item.season_number
            episode_number = event.content_number

            if media_id not in released_episodes:
                released_episodes[media_id] = {}

            if (
                season_number not in released_episodes[media_id]
                or episode_number > released_episodes[media_id][season_number]
            ):
                released_episodes[media_id][season_number] = episode_number

        # Calculate total released episodes per TV show
        for tv in tv_list:
            tv_episodes = released_episodes.get(tv.item.media_id, {})
            tv.max_progress = sum(tv_episodes.values()) if tv_episodes else 0

    def _annotate_animeseason_released_episodes(self, season_list, current_datetime):
        """Annotate AnimeSeason instances with the number of released episodes."""
        current_date = current_datetime.date()
        for season in season_list:
            try:
                season.max_progress = providers.tvdb.get_released_episode_count(
                    season.item.media_id,
                    season.item.season_number,
                    current_date,
                )
            except providers.services.MetadataNotCachedError:
                # Home renders from the cache only; the episode total shows
                # again once the season's metadata is cached.
                season.max_progress = None

    def fetch_media_for_items(self, media_types, item_ids, user, status_filter=None):
        """Fetch media objects for given items, optionally filtering by status.

        Args:
            media_types: Iterable of media type strings to query
            item_ids: QuerySet or list of item IDs to fetch media for
            user: User to filter media by
            status_filter: Optional status value to filter by

        Returns:
            dict mapping item_id to media object
        """
        media_by_item_id = {}

        for media_type in media_types:
            model = apps.get_model("app", media_type)

            if media_type in EPISODE_MEDIA_TYPES:
                filter_kwargs = {
                    "item__in": item_ids,
                    "related_season__user": user,
                }
                if status_filter:
                    filter_kwargs["related_season__status"] = status_filter
            else:
                filter_kwargs = {
                    "item__in": item_ids,
                    "user": user,
                }
                if status_filter:
                    filter_kwargs["status"] = status_filter

            queryset = model.objects.filter(**filter_kwargs).select_related("item")
            queryset = self._apply_prefetch_related(queryset, media_type)
            self.annotate_max_progress(queryset, media_type)

            for entry in queryset:
                media_by_item_id.setdefault(entry.item_id, entry)

        return media_by_item_id

    def get_media(
        self,
        user,
        media_type,
        instance_id,
    ):
        """Get user media object given the media type and item."""
        model = apps.get_model(app_label="app", model_name=media_type)
        params = self._get_media_params(
            user,
            media_type,
            instance_id,
        )

        return model.objects.get(**params)

    def get_media_prefetch(
        self,
        user,
        media_type,
        instance_id,
    ):
        """Get user media object with prefetch_related applied."""
        model = apps.get_model(app_label="app", model_name=media_type)
        params = self._get_media_params(
            user,
            media_type,
            instance_id,
        )

        queryset = model.objects.filter(**params)

        queryset = self._apply_prefetch_related(queryset, media_type)
        self.annotate_max_progress(queryset, media_type)

        return queryset.get()

    def _get_media_params(
        self,
        user,
        media_type,
        instance_id,
    ):
        """Get the common filter parameters for media queries."""
        params = {"id": instance_id}

        if media_type in EPISODE_MEDIA_TYPES:
            params["related_season__user"] = user
        else:
            params["user"] = user

        return params

    def filter_media(
        self,
        user,
        media_id,
        media_type,
        source,
        *,
        season_number=None,
        episode_number=None,
    ):
        """Filter media objects based on parameters."""
        model = apps.get_model(app_label="app", model_name=media_type)
        params = self._filter_media_params(
            media_type,
            media_id,
            source,
            user,
            season_number=season_number,
            episode_number=episode_number,
        )

        queryset = model.objects.filter(**params)

        # Match get_media_list's "most current repeat" ordering so the detail
        # page (which picks user_medias[0]/.first() from this queryset) shows
        # the same repeat row as the grid, instead of falling back to the
        # model's default `-created_at` ordering. These agree for live usage
        # but diverge for bulk-imported history, where repeat rows can land
        # in an order unrelated to their real end_date chronology - see the
        # identical comment in get_media_list.
        if media_type not in MEDIA_TYPES_WITH_COMPUTED_DATES:
            queryset = queryset.order_by(
                F("end_date").desc(nulls_first=True),
                F("created_at").desc(),
            )

        return queryset

    def filter_media_prefetch(
        self,
        user,
        media_id,
        media_type,
        source,
        *,
        season_number=None,
        episode_number=None,
    ):
        """Filter user media object with prefetch_related applied."""
        queryset = self.filter_media(
            user,
            media_id,
            media_type,
            source,
            season_number=season_number,
            episode_number=episode_number,
        ).select_related("item")
        queryset = self._apply_prefetch_related(queryset, media_type)
        self.annotate_max_progress(queryset, media_type)

        return queryset

    def _filter_media_params(
        self,
        media_type,
        media_id,
        source,
        user,
        *,
        season_number=None,
        episode_number=None,
    ):
        """Get the common filter parameters for media queries."""
        params = {
            "item__media_type": media_type,
            "item__source": source,
            "item__media_id": media_id,
        }

        if media_type in SEASON_MEDIA_TYPES:
            params["item__season_number"] = season_number
            params["user"] = user
        elif media_type in EPISODE_MEDIA_TYPES:
            params["item__season_number"] = season_number
            params["item__episode_number"] = episode_number
            params["related_season__user"] = user
        else:
            params["user"] = user

        return params


class BasicMedia(Media):
    """Model for basic media types."""

    objects = MediaManager()
