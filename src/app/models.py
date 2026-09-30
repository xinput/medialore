import logging
import uuid

import requests
from django.apps import apps
from django.conf import settings
from django.core.validators import (
    DecimalValidator,
    MaxValueValidator,
    MinValueValidator,
)
from django.db import models
from django.db.models import (
    CheckConstraint,
    Count,
    F,
    Max,
    Prefetch,
    Q,
    UniqueConstraint,
    Window,
)
from django.db.models.functions import RowNumber
from django.utils import timezone
from model_utils import FieldTracker
from model_utils.fields import MonitorField
from simple_history.models import HistoricalRecords
from simple_history.utils import bulk_create_with_history, bulk_update_with_history

import app
import events
import users
from app import providers
from app.mixins import CalendarTriggerMixin

logger = logging.getLogger(__name__)


class Sources(models.TextChoices):
    """Choices for the source of the item."""

    TMDB = "tmdb", "The Movie Database"
    MAL = "mal", "MyAnimeList"
    MANGAUPDATES = "mangaupdates", "MangaUpdates"
    IGDB = "igdb", "Internet Game Database"
    OPENLIBRARY = "openlibrary", "Open Library"
    HARDCOVER = "hardcover", "Hardcover"
    COMICVINE = "comicvine", "Comic Vine"
    BGG = "bgg", "BoardGameGeek"
    TVDB = "tvdb", "TheTVDB"
    MANUAL = "manual", "Manual"


class MediaTypes(models.TextChoices):
    """Choices for the media type of the item."""

    TV = "tv", "TV Show"
    SEASON = "season", "TV Season"
    EPISODE = "episode", "Episode"
    MOVIE = "movie", "Movie"
    ANIME = "anime", "Anime"
    ANIME_SERIES = "animeseries", "Anime Series"
    ANIME_SEASON = "animeseason", "Anime Season"
    ANIME_EPISODE = "animeepisode", "Anime Episode"
    MANGA = "manga", "Manga"
    GAME = "game", "Game"
    BOOK = "book", "Book"
    COMIC = "comic", "Comic"
    BOARDGAME = "boardgame", "Boardgame"


# Media types grouped by their level in the series -> season -> episode
# hierarchy. TV and TVDB-backed anime mirror each other level by level, so
# check membership in these sets rather than comparing against the TV type
# alone - otherwise anime is silently left out.
SERIES_MEDIA_TYPES = frozenset(
    {MediaTypes.TV.value, MediaTypes.ANIME_SERIES.value},
)
SEASON_MEDIA_TYPES = frozenset(
    {MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value},
)
EPISODE_MEDIA_TYPES = frozenset(
    {MediaTypes.EPISODE.value, MediaTypes.ANIME_EPISODE.value},
)
# The TVDB-backed anime hierarchy (not the flat MAL-backed ``anime`` type).
ANIME_HIERARCHY_MEDIA_TYPES = frozenset(
    {
        MediaTypes.ANIME_SERIES.value,
        MediaTypes.ANIME_SEASON.value,
        MediaTypes.ANIME_EPISODE.value,
    },
)

# TV/Season/AnimeSeries/AnimeSeason compute end_date/progressed_at as
# read-only @property methods (aggregated from their episodes' real
# end_date), not stored DB columns - an F("end_date") queryset annotation
# would fail on these with "Cannot resolve keyword 'end_date' into field".
MEDIA_TYPES_WITH_COMPUTED_DATES = SERIES_MEDIA_TYPES | SEASON_MEDIA_TYPES


class Item(CalendarTriggerMixin, models.Model):
    """Model to store basic information about media items."""

    # limited by uuid for manual entries
    media_id = models.CharField(max_length=36)
    source = models.CharField(
        max_length=20,
        choices=Sources,
    )
    media_type = models.CharField(
        max_length=15,
        choices=MediaTypes,
        default=MediaTypes.MOVIE.value,
    )
    title = models.TextField()
    title_en = models.TextField(
        blank=True,
        default="",
        help_text="English title, from TMDB's translations data. Empty when "
        "unavailable (non-TMDB sources, or no English translation entry).",
    )
    image = models.URLField()  # if add default, custom media entry will show the value
    season_number = models.PositiveIntegerField(null=True, blank=True)
    episode_number = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        """Meta options for the model."""

        constraints = [
            # Ensures items without season/episode numbers are unique
            UniqueConstraint(
                fields=["media_id", "source", "media_type"],
                condition=Q(season_number__isnull=True, episode_number__isnull=True),
                name="unique_item_without_season_episode",
            ),
            # Ensures seasons are unique within a show
            UniqueConstraint(
                fields=["media_id", "source", "media_type", "season_number"],
                condition=Q(season_number__isnull=False, episode_number__isnull=True),
                name="unique_item_with_season",
            ),
            # Ensures episodes are unique within a season
            UniqueConstraint(
                fields=[
                    "media_id",
                    "source",
                    "media_type",
                    "season_number",
                    "episode_number",
                ],
                condition=Q(season_number__isnull=False, episode_number__isnull=False),
                name="unique_item_with_season_episode",
            ),
            # Enforces that season items must have a season number but no episode number
            CheckConstraint(
                condition=Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.ANIME_SEASON.value,
                    ],
                    season_number__isnull=False,
                    episode_number__isnull=True,
                )
                | ~Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.ANIME_SEASON.value,
                    ],
                ),
                name="season_number_required_for_season",
            ),
            # Enforces that episode items must have both season and episode numbers
            CheckConstraint(
                condition=Q(
                    media_type__in=[
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                    season_number__isnull=False,
                    episode_number__isnull=False,
                )
                | ~Q(
                    media_type__in=[
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                ),
                name="season_and_episode_required_for_episode",
            ),
            # Prevents season/episode numbers from being set on non-season/episode
            # media types
            CheckConstraint(
                condition=Q(
                    ~Q(
                        media_type__in=[
                            MediaTypes.SEASON.value,
                            MediaTypes.EPISODE.value,
                            MediaTypes.ANIME_SEASON.value,
                            MediaTypes.ANIME_EPISODE.value,
                        ],
                    ),
                    season_number__isnull=True,
                    episode_number__isnull=True,
                )
                | Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_SEASON.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                ),
                name="no_season_episode_for_other_types",
            ),
            # Validate source choices
            CheckConstraint(
                condition=Q(source__in=Sources.values),
                name="%(app_label)s_%(class)s_source_valid",
            ),
            # Validate media_type choices
            CheckConstraint(
                condition=Q(media_type__in=MediaTypes.values),
                name="%(app_label)s_%(class)s_media_type_valid",
            ),
        ]
        ordering = ["media_id"]

    def __str__(self):
        """Return the name of the item."""
        return self.name_with_suffix(self.title)

    def name_with_suffix(self, title):
        """Append the season/episode suffix (if any) to an arbitrary title string.

        Shared by __str__ and display_title so a language-swapped title gets
        the same " S{n}E{n}" suffix as the default title.
        """
        name = title
        if self.season_number is not None:
            name += f" S{self.season_number}"
            if self.episode_number is not None:
                name += f"E{self.episode_number}"
        return name

    @classmethod
    def generate_manual_id(cls):
        """Generate a new ID for manual items.

        Uses a UUID to ensure uniqueness.
        """
        return str(uuid.uuid4())

    def fetch_releases(self, delay):
        """Fetch releases for the item."""
        if self._disable_calendar_triggers:
            return

        season_parent_types = {
            MediaTypes.SEASON.value: MediaTypes.TV.value,
            MediaTypes.ANIME_SEASON.value: MediaTypes.ANIME_SERIES.value,
        }
        parent_media_type = season_parent_types.get(self.media_type)

        if parent_media_type:
            # Get or create the parent show item for this season
            try:
                parent_item = Item.objects.get(
                    media_id=self.media_id,
                    source=self.source,
                    media_type=parent_media_type,
                )
            except Item.DoesNotExist:
                # Get metadata for the parent show
                parent_metadata = providers.services.get_media_metadata(
                    parent_media_type,
                    self.media_id,
                    self.source,
                )
                parent_item = Item.objects.create(
                    media_id=self.media_id,
                    source=self.source,
                    media_type=parent_media_type,
                    title=parent_metadata["title"],
                    title_en=parent_metadata.get("title_en", ""),
                    image=parent_metadata["image"],
                )
                logger.info(
                    "Created %s item %s for season %s",
                    parent_media_type,
                    parent_item,
                    self,
                )

            # Process the parent item instead of the season
            items_to_process = [parent_item]
        else:
            items_to_process = [self]

        if delay:
            events.tasks.reload_calendar.delay(items_to_process=items_to_process)
        else:
            events.tasks.reload_calendar(items_to_process=items_to_process)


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

    def __init__(self, media, episode):
        """Store the wrapped season and the episode this entry represents."""
        self._media = media
        self._episode = episode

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

        if (
            media_type in SEASON_MEDIA_TYPES
            and user.hide_specials
        ):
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

        return self._sort_generic_media_list(queryset, sort_filter)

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
        """Get a single flat, cross-media-type "recently watched" list.

        Unlike get_home_status_flat, this ignores status entirely (any
        status qualifies, filtered by progress>0 instead) and sorts by
        end_date descending (falling back to progressed_at/created_at for
        rows with no end_date yet, e.g. a partially-watched in-progress
        item) rather than the user's chosen sort_by.

        Episode-level expansion (see _expand_recently_watched_episodes)
        means this list can run into the thousands, so pagination is a
        fixed-size `offset`/`items_limit` window rather than "everything
        after the first page" - the latter previously made "load more"
        try to fetch and render every remaining item in one go.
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

        total_count = len(combined)
        paginated_list = combined[offset : offset + items_limit]

        return {
            "items": paginated_list,
            "total": total_count,
        }

    def _expand_recently_watched_episodes(self, media_list):
        """Turn each season into one entry per watched episode.

        Without this, a season with several episodes watched in one
        sitting would collapse to a single row showing only the last one.
        """
        expanded = []
        for media in media_list:
            watched_episodes = sorted(
                (
                    episode
                    for episode in media.episodes.all()
                    if episode.end_date is not None
                ),
                key=lambda episode: episode.end_date,
                reverse=True,
            )
            expanded.extend(
                RecentlyWatchedEpisodeEntry(media, episode)
                for episode in watched_episodes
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
            season.max_progress = providers.tvdb.get_released_episode_count(
                season.item.media_id,
                season.item.season_number,
                current_date,
            )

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


class Status(models.TextChoices):
    """Choices for item status."""

    COMPLETED = "Completed", "Completed"
    IN_PROGRESS = "In progress", "In Progress"
    PLANNING = "Planning", "Planning"
    PAUSED = "Paused", "Paused"
    DROPPED = "Dropped", "Dropped"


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


def recompute_tv_status(tv):
    """Recompute tv.status from its seasons; persist + return new value if changed."""
    target_status = _compute_rollup_status(tv.seasons.select_related("item"))
    if tv.status == target_status:
        return None

    tv.status = target_status
    bulk_update_with_history([tv], TV, fields=["status"], default_user=tv.user)
    return target_status


def recompute_anime_series_status(series):
    """Recompute series.status from its seasons; return the new value."""
    target_status = _compute_rollup_status(series.anime_seasons.select_related("item"))
    if series.status == target_status:
        return None

    series.status = target_status
    bulk_update_with_history(
        [series],
        AnimeSeries,
        fields=["status"],
        default_user=series.user,
    )
    return target_status


class UserMessageLevel(models.TextChoices):
    """Choices for persistent user messages."""

    SUCCESS = "success", "Success"
    WARNING = "warning", "Warning"
    ERROR = "error", "Error"
    INFO = "info", "Info"


class UserMessage(models.Model):
    """Persistent user notification shown in the toast UI."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    level = models.CharField(
        max_length=20,
        choices=UserMessageLevel,
        default=UserMessageLevel.INFO,
    )
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    shown_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["user", "shown_at"],
                name="app_umsg_user_shown_idx",
            ),
        ]

    def __str__(self):
        """Return the message text."""
        return self.message

    @property
    def tags(self):
        """Return a Django-messages-compatible level tag."""
        return self.level


class Media(models.Model):
    """Abstract model for all media types."""

    history = HistoricalRecords(
        cascade_delete_history=True,
        inherit=True,
        excluded_fields=[
            "item",
            "progressed_at",
            "user",
            "related_tv",
            "created_at",
        ],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    score = models.DecimalField(
        null=True,
        blank=True,
        max_digits=3,
        decimal_places=1,
        validators=[
            DecimalValidator(3, 1),
            MinValueValidator(0),
            MaxValueValidator(10),
        ],
    )
    progress = models.PositiveIntegerField(default=0)
    progressed_at = MonitorField(monitor="progress")
    status = models.CharField(
        max_length=20,
        choices=Status,
        default=Status.COMPLETED.value,
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        """Meta options for the model."""

        abstract = True
        ordering = ["user", "item", "-created_at"]

    def __str__(self):
        """Return the title of the media."""
        return self.item.__str__()

    def save(self, *args, **kwargs):
        """Save the media instance."""
        is_new = self.pk is None
        progress_before_hooks = self.progress

        if self.tracker.has_changed("progress"):
            self.process_progress()

        if self.tracker.has_changed("status"):
            self.process_status()

        if self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

        progress_changed_internally = self.progress != progress_before_hooks

        super().save(*args, **kwargs)

        if is_new and progress_changed_internally and self.end_date is not None:
            self._backdate_progressed_at()

    def _backdate_progressed_at(self):
        """Pin a freshly-created row's progressed_at to its end_date.

        progressed_at is a MonitorField that unconditionally overwrites
        itself to now() whenever `progress` changes between construction and
        save() (see model_utils.fields.MonitorField.pre_save) - which just
        happened above, since process_status()/process_progress() moved
        progress from its constructor value to max_progress. That's correct
        for a live "just watched now" completion, but wrong for a fresh
        Completed track with an explicit historical end_date (e.g. picked
        via the "use release date" checkbox) - MonitorField has no way to
        know the difference, so it always stamps "now".

        Import paths don't hit this: they construct the instance with its
        final progress value already in the constructor kwargs (or bulk_create
        entirely, bypassing save()), so MonitorField never sees a change to
        override in the first place - see
        integrations.imports.helpers.backdate_media_instance for the same
        end_date-is-ground-truth rule applied there, and only step in this
        way when this save() is the one causing the change (the
        progress_changed_internally guard above) so an import/webhook path
        that deliberately picked a different progressed_at than end_date is
        never second-guessed.

        A plain queryset update() bypasses per-instance save()/MonitorField
        entirely, same approach sync_score_to_repeats already uses.
        """
        self.__class__.objects.filter(pk=self.pk).update(
            progressed_at=self.end_date,
        )
        self.progressed_at = self.end_date

    def sync_score_to_repeats(self):
        """Propagate a score change to every repeat row of this user+item.

        Score is a rating of the movie/show itself, not of one specific
        watch-through - repeats are separate rows (one per rewatch) but must
        always agree on score, so editing it from any repeat updates them all.
        """
        self.__class__.objects.filter(user=self.user, item=self.item).update(
            score=self.score,
        )

    def create_user_message(self, message, level):
        """Create a persistent user notification."""
        message_context = str(self)
        if message_context and not message.startswith(message_context):
            message = f"{message_context} {message}"

        logger.info("Creating user message for %s: %s", self.user, message)

        UserMessage.objects.create(
            user=self.user,
            level=level,
            message=message,
        )

    def process_progress(self):
        """Update fields depending on the progress of the media."""
        if self.progress < 0:
            self.progress = 0
        elif self.status == Status.IN_PROGRESS.value:
            max_progress = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
            )["max_progress"]

            if max_progress:
                self.progress = min(self.progress, max_progress)

                if self.progress == max_progress:
                    self.status = Status.COMPLETED.value

                    now = timezone.now().replace(second=0, microsecond=0)
                    self.end_date = now

    def process_status(self):
        """Update fields depending on the status of the media."""
        if self.status == Status.COMPLETED.value:
            max_progress = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
            )["max_progress"]

            if max_progress:
                self.progress = max_progress

        self.item.fetch_releases(delay=True)

    @property
    def formatted_score(self):
        """Return as int if score is 10.0 or 0.0, otherwise show decimal."""
        if self.score is not None:
            max_score = 10
            min_score = 0
            if self.score in (max_score, min_score):
                return int(self.score)
            return self.score
        return None

    @property
    def formatted_progress(self):
        """Return the progress of the media in a formatted string."""
        return str(self.progress)

    def increase_progress(self):
        """Increase the progress of the media by one."""
        self.progress += 1
        self.save()
        logger.info("Incresed progress of %s to %s", self, self.progress)

    def decrease_progress(self):
        """Decrease the progress of the media by one."""
        self.progress -= 1
        self.save()
        logger.info("Decreased progress of %s to %s", self, self.progress)


class BasicMedia(Media):
    """Model for basic media types."""

    objects = MediaManager()


class TV(Media):
    """Model for TV shows."""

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
                and not self.seasons.filter(status=Status.IN_PROGRESS.value).exists()
            ):
                self._start_next_available_season()

            elif self.status == Status.PLANNING.value and not self.seasons.exists():
                self._start_planning_season()

            self.item.fetch_releases(delay=True)

    @property
    def progress(self):
        """Return the total episodes watched for the TV show."""
        return sum(
            season.progress
            for season in self.seasons.all()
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
            for season in self.seasons.all()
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
            for season in self.seasons.all()
            if season.progressed_at and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    @property
    def start_date(self):
        """Return the date of the first episode watched."""
        dates = [
            season.start_date
            for season in self.seasons.all()
            if season.start_date and season.item.season_number != 0
        ]
        return min(dates) if dates else None

    @property
    def end_date(self):
        """Return the date of the last episode watched."""
        dates = [
            season.end_date
            for season in self.seasons.all()
            if season.end_date and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    def _completed(self):
        """Create remaining seasons and episodes for a TV show."""
        tv_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        max_progress = tv_metadata["max_progress"]

        if not max_progress or self.progress > max_progress:
            return

        seasons_to_create = []
        seasons_to_update = []
        episodes_to_create = []
        current_date = timezone.localdate()

        season_numbers = [
            season["season_number"]
            for season in tv_metadata["related"]["seasons"]
            if season["season_number"] != 0
        ]
        tv_with_seasons_metadata = providers.services.get_media_metadata(
            "tv_with_seasons",
            self.item.media_id,
            self.item.source,
            season_numbers,
        )
        for season_number in season_numbers:
            season_metadata = tv_with_seasons_metadata[f"season/{season_number}"]

            item, _ = Item.objects.update_or_create(
                media_id=self.item.media_id,
                source=self.item.source,
                media_type=MediaTypes.SEASON.value,
                season_number=season_number,
                defaults={
                    "title": self.item.title,
                    "title_en": self.item.title_en,
                    "image": season_metadata["image"],
                },
            )
            try:
                season_instance = Season.objects.get(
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

            except Season.DoesNotExist:
                season_instance = Season(
                    item=item,
                    score=None,
                    notes="",
                    related_tv=self,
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

        bulk_create_with_history(seasons_to_create, Season)
        bulk_update_with_history(seasons_to_update, Season, ["status"])

        for season_instance in seasons_to_create + seasons_to_update:
            season_metadata = tv_with_seasons_metadata[
                f"season/{season_instance.item.season_number}"
            ]
            episodes_to_create.extend(
                season_instance.get_remaining_eps(
                    season_metadata,
                    current_date=current_date,
                ),
            )
        bulk_create_with_history(episodes_to_create, Episode)

        if episodes_to_create:
            created_episodes_count = len(episodes_to_create)
            episode_label = "episode" if created_episodes_count == 1 else "episodes"
            self.create_user_message(
                f"had {created_episodes_count} released {episode_label} marked "
                "as watched automatically.",
                level=UserMessageLevel.INFO,
            )

        new_status = recompute_tv_status(self)
        if new_status is not None and new_status != Status.COMPLETED.value:
            self.create_user_message(
                "was left in progress because unreleased episodes or seasons remain.",
                level=UserMessageLevel.WARNING,
            )

    def _start_planning_season(self):
        """Create the earliest season as a Planning placeholder for the watchlist."""
        tv_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        related_seasons = [
            season
            for season in tv_metadata.get("related", {}).get("seasons", [])
            if season["season_number"] != 0
        ]
        if not related_seasons:
            return

        season_data = min(related_seasons, key=lambda season: season["season_number"])

        item, _ = Item.objects.update_or_create(
            media_id=self.item.media_id,
            source=self.item.source,
            media_type=MediaTypes.SEASON.value,
            season_number=season_data["season_number"],
            defaults={
                "title": self.item.title,
                "title_en": self.item.title_en,
                "image": season_data.get("image", ""),
            },
        )
        season = Season(
            item=item,
            user=self.user,
            related_tv=self,
            status=Status.PLANNING.value,
        )
        bulk_create_with_history([season], Season)

    def _mark_in_progress_seasons_as_dropped(self):
        """Mark all in-progress seasons as dropped."""
        in_progress_seasons = list(
            self.seasons.filter(status=Status.IN_PROGRESS.value),
        )

        for season in in_progress_seasons:
            season.status = Status.DROPPED.value

        if in_progress_seasons:
            bulk_update_with_history(
                in_progress_seasons,
                Season,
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
            for season in self.seasons.filter(
                item__season_number__gt=min_season_number,
            ).order_by("item__season_number")
        }
        tv_metadata = providers.services.get_media_metadata(
            self.item.media_type,
            self.item.media_id,
            self.item.source,
        )
        related_seasons = tv_metadata.get("related", {}).get("seasons", [])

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
                if next_unwatched_season is None:
                    item, _ = Item.objects.update_or_create(
                        media_id=self.item.media_id,
                        source=self.item.source,
                        media_type=MediaTypes.SEASON.value,
                        season_number=season_number,
                        defaults={
                            "title": self.item.title,
                            "title_en": self.item.title_en,
                            "image": season_data.get("image", ""),
                        },
                    )
                    planning_season = Season(
                        item=item,
                        user=self.user,
                        related_tv=self,
                        status=Status.PLANNING.value,
                    )
                    bulk_create_with_history([planning_season], Season)
                break

            if next_unwatched_season is None:
                item, _ = Item.objects.update_or_create(
                    media_id=self.item.media_id,
                    source=self.item.source,
                    media_type=MediaTypes.SEASON.value,
                    season_number=season_number,
                    defaults={
                        "title": self.item.title,
                        "title_en": self.item.title_en,
                        "image": season_data["image"],
                    },
                )

                next_unwatched_season = Season(
                    item=item,
                    user=self.user,
                    related_tv=self,
                    status=Status.IN_PROGRESS.value,
                )
                bulk_create_with_history([next_unwatched_season], Season)
                season_started = True
                started_season_number = season_number
                break

            if next_unwatched_season.status != Status.IN_PROGRESS.value:
                next_unwatched_season.status = Status.IN_PROGRESS.value
                bulk_update_with_history(
                    [next_unwatched_season],
                    Season,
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
                TV,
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

        new_status = recompute_tv_status(self)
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


class Season(Media):
    """Model for seasons of TV shows."""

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

    def __str__(self):
        """Return the title of the media and season number."""
        return f"{self.item.title} S{self.item.season_number}"

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        # if related_tv is not set
        if self.related_tv_id is None:
            self.related_tv = self.get_tv()

        if self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

        super(Media, self).save(*args, **kwargs)

        if self.tracker.has_changed("status"):
            if self.status == Status.COMPLETED.value:
                season_metadata = providers.services.get_media_metadata(
                    MediaTypes.SEASON.value,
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
                        Episode,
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
                    self.related_tv._handle_completed_season(
                        self.item.season_number,
                    )
                else:
                    self.status = target_status
                    bulk_update_with_history(
                        [self],
                        Season,
                        fields=["status"],
                    )
                    self.create_user_message(
                        "was left in progress because unreleased episodes remain.",
                        level=UserMessageLevel.WARNING,
                    )
                    recompute_tv_status(self.related_tv)

            else:
                recompute_tv_status(self.related_tv)

            self.item.fetch_releases(delay=True)

    def _get_latest_watched_episode_number(self):
        """Return the highest watched episode number for the season."""
        if self.pk is None:
            return 0

        latest_watched_ep_num = Episode.objects.filter(related_season=self).aggregate(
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
        try:
            season_metadata = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )
        except (
            requests.exceptions.RequestException,
            providers.services.ProviderAPIError,
        ):
            logger.warning(
                "Failed to fetch episode title for %s S%sE%s",
                self.item.title,
                self.item.season_number,
                episode.item.episode_number,
                exc_info=True,
            )
            return None
        for ep in season_metadata.get("episodes", []):
            if ep["episode_number"] == episode.item.episode_number:
                return ep.get("name") or ep.get("title")
        return None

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
            MediaTypes.SEASON.value,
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

        episode = Episode.objects.create(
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

        episodes = Episode.objects.filter(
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

            episode_db = Episode(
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
                MediaTypes.SEASON.value,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )

        image = settings.IMG_NONE
        for episode in season_metadata["episodes"]:
            if episode["episode_number"] == int(episode_number):
                if episode.get("still_path"):
                    image = (
                        f"https://image.tmdb.org/t/p/original{episode['still_path']}"
                    )
                elif "image" in episode:
                    # for manual seasons
                    image = episode["image"]
                else:
                    image = settings.IMG_NONE
                break

        item, _ = Item.objects.update_or_create(
            media_id=self.item.media_id,
            source=self.item.source,
            media_type=MediaTypes.EPISODE.value,
            season_number=self.item.season_number,
            episode_number=episode_number,
            defaults={
                "title": self.item.title,
                "title_en": self.item.title_en,
                "image": image,
            },
        )

        return item


class Episode(models.Model):
    """Model for episodes of a season."""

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

    def __str__(self):
        """Return the season and episode number."""
        return self.item.__str__()

    def save(self, *args, **kwargs):
        """Save the episode instance."""
        super().save(*args, **kwargs)

        season_number = self.item.season_number
        tv_with_seasons_metadata = providers.services.get_media_metadata(
            "tv_with_seasons",
            self.item.media_id,
            self.item.source,
            [season_number],
        )
        season_metadata = tv_with_seasons_metadata[f"season/{season_number}"]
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
                    Season,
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
                Season,
                fields=["status"],
            )

        if season_just_completed:
            self.related_season.related_tv._handle_completed_season(season_number)
        elif not all_watched:
            recompute_tv_status(self.related_season.related_tv)

    def delete(self, *args, **kwargs):
        """Delete the episode instance and update parent statuses if needed."""
        season = self.related_season
        tv = season.related_tv
        deleted_episode_number = self.item.episode_number

        super().delete(*args, **kwargs)

        self._update_parent_statuses_after_delete(season, tv, deleted_episode_number)

    def _update_parent_statuses_after_delete(self, season, tv, deleted_episode_number):
        """Move completed parents back to in progress after unwatching progress."""
        season.refresh_from_db()
        tv.refresh_from_db()

        if (
            season.status == Status.COMPLETED.value
            and season.progress < deleted_episode_number
        ):
            season.status = Status.IN_PROGRESS.value
            bulk_update_with_history(
                [season],
                Season,
                fields=["status"],
                default_user=season.user,
            )

        recompute_tv_status(tv)


class AnimeSeries(Media):
    """Model for TVDB-backed anime series."""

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
                and not self.anime_seasons.filter(
                    status=Status.IN_PROGRESS.value,
                ).exists()
            ):
                self._start_next_available_season()

            elif (
                self.status == Status.PLANNING.value and not self.anime_seasons.exists()
            ):
                self._start_planning_season()

            self.item.fetch_releases(delay=True)

    @property
    def progress(self):
        """Return the total episodes watched for the anime series."""
        return sum(
            season.progress
            for season in self.anime_seasons.all()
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
            for season in self.anime_seasons.all()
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
            for season in self.anime_seasons.all()
            if season.progressed_at and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    @property
    def start_date(self):
        """Return the date of the first episode watched."""
        dates = [
            season.start_date
            for season in self.anime_seasons.all()
            if season.start_date and season.item.season_number != 0
        ]
        return min(dates) if dates else None

    @property
    def end_date(self):
        """Return the date of the last episode watched."""
        dates = [
            season.end_date
            for season in self.anime_seasons.all()
            if season.end_date and season.item.season_number != 0
        ]
        return max(dates) if dates else None

    def _completed(self):
        """Create remaining seasons and episodes for an anime series."""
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
            "anime_series_with_seasons",
            self.item.media_id,
            self.item.source,
            season_numbers,
        )
        for season_number in season_numbers:
            season_metadata = series_with_seasons_metadata[f"season/{season_number}"]

            item, _ = Item.objects.update_or_create(
                media_id=self.item.media_id,
                source=self.item.source,
                media_type=MediaTypes.ANIME_SEASON.value,
                season_number=season_number,
                defaults={
                    "title": self.item.title,
                    "image": season_metadata["image"],
                },
            )
            try:
                season_instance = AnimeSeason.objects.get(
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

            except AnimeSeason.DoesNotExist:
                season_instance = AnimeSeason(
                    item=item,
                    score=None,
                    notes="",
                    related_series=self,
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

        bulk_create_with_history(seasons_to_create, AnimeSeason)
        bulk_update_with_history(seasons_to_update, AnimeSeason, ["status"])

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
        bulk_create_with_history(episodes_to_create, AnimeEpisode)

        if episodes_to_create:
            created_episodes_count = len(episodes_to_create)
            episode_label = "episode" if created_episodes_count == 1 else "episodes"
            self.create_user_message(
                f"had {created_episodes_count} released {episode_label} marked "
                "as watched automatically.",
                level=UserMessageLevel.INFO,
            )

        new_status = recompute_anime_series_status(self)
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
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=season_data["season_number"],
            defaults={
                "title": self.item.title,
                "image": season_data.get("image", ""),
            },
        )
        season = AnimeSeason(
            item=item,
            user=self.user,
            related_series=self,
            status=Status.PLANNING.value,
        )
        bulk_create_with_history([season], AnimeSeason)

    def _mark_in_progress_seasons_as_dropped(self):
        """Mark all in-progress seasons as dropped."""
        in_progress_seasons = list(
            self.anime_seasons.filter(status=Status.IN_PROGRESS.value),
        )

        for season in in_progress_seasons:
            season.status = Status.DROPPED.value

        if in_progress_seasons:
            bulk_update_with_history(
                in_progress_seasons,
                AnimeSeason,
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
            for season in self.anime_seasons.filter(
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
                if next_unwatched_season is None:
                    item, _ = Item.objects.update_or_create(
                        media_id=self.item.media_id,
                        source=self.item.source,
                        media_type=MediaTypes.ANIME_SEASON.value,
                        season_number=season_number,
                        defaults={
                            "title": self.item.title,
                            "image": season_data.get("image", ""),
                        },
                    )
                    planning_season = AnimeSeason(
                        item=item,
                        user=self.user,
                        related_series=self,
                        status=Status.PLANNING.value,
                    )
                    bulk_create_with_history([planning_season], AnimeSeason)
                break

            if next_unwatched_season is None:
                item, _ = Item.objects.update_or_create(
                    media_id=self.item.media_id,
                    source=self.item.source,
                    media_type=MediaTypes.ANIME_SEASON.value,
                    season_number=season_number,
                    defaults={
                        "title": self.item.title,
                        "image": season_data["image"],
                    },
                )

                next_unwatched_season = AnimeSeason(
                    item=item,
                    user=self.user,
                    related_series=self,
                    status=Status.IN_PROGRESS.value,
                )
                bulk_create_with_history([next_unwatched_season], AnimeSeason)
                season_started = True
                started_season_number = season_number
                break

            if next_unwatched_season.status != Status.IN_PROGRESS.value:
                next_unwatched_season.status = Status.IN_PROGRESS.value
                bulk_update_with_history(
                    [next_unwatched_season],
                    AnimeSeason,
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
                AnimeSeries,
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

        new_status = recompute_anime_series_status(self)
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


class AnimeSeason(Media):
    """Model for seasons of TVDB-backed anime series."""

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

    def __str__(self):
        """Return the title of the media and season number."""
        return f"{self.item.title} S{self.item.season_number}"

    @tracker  # postpone field reset until after the save
    def save(self, *args, **kwargs):
        """Save the media instance."""
        # if related_series is not set
        if self.related_series_id is None:
            self.related_series = self.get_series()

        if self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

        super(Media, self).save(*args, **kwargs)

        if self.tracker.has_changed("status"):
            if self.status == Status.COMPLETED.value:
                season_metadata = providers.services.get_media_metadata(
                    MediaTypes.ANIME_SEASON.value,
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
                        AnimeEpisode,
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
                    self.related_series._handle_completed_season(
                        self.item.season_number,
                    )
                else:
                    self.status = target_status
                    bulk_update_with_history(
                        [self],
                        AnimeSeason,
                        fields=["status"],
                    )
                    self.create_user_message(
                        "was left in progress because unreleased episodes remain.",
                        level=UserMessageLevel.WARNING,
                    )
                    recompute_anime_series_status(self.related_series)

            else:
                recompute_anime_series_status(self.related_series)

            self.item.fetch_releases(delay=True)

    def _get_latest_watched_episode_number(self):
        """Return the highest watched episode number for the season."""
        if self.pk is None:
            return 0

        latest_watched_ep_num = AnimeEpisode.objects.filter(
            related_season=self,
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
        try:
            season_metadata = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )
        except (
            requests.exceptions.RequestException,
            providers.services.ProviderAPIError,
        ):
            logger.warning(
                "Failed to fetch episode title for %s S%sE%s",
                self.item.title,
                self.item.season_number,
                episode.item.episode_number,
                exc_info=True,
            )
            return None
        for ep in season_metadata.get("episodes", []):
            if ep["episode_number"] == episode.item.episode_number:
                return ep.get("name") or ep.get("title")
        return None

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
            MediaTypes.ANIME_SEASON.value,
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

        episode = AnimeEpisode.objects.create(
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

        episodes = AnimeEpisode.objects.filter(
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

        # Create AnimeEpisode objects for the remaining episodes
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

            episode_db = AnimeEpisode(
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
                MediaTypes.ANIME_SEASON.value,
                self.item.media_id,
                self.item.source,
                [self.item.season_number],
            )

        image = settings.IMG_NONE
        for episode in season_metadata["episodes"]:
            if episode["episode_number"] == int(episode_number):
                image = episode.get("image") or settings.IMG_NONE
                break

        item, _ = Item.objects.update_or_create(
            media_id=self.item.media_id,
            source=self.item.source,
            media_type=MediaTypes.ANIME_EPISODE.value,
            season_number=self.item.season_number,
            episode_number=episode_number,
            defaults={
                "title": self.item.title,
                "image": image,
            },
        )

        return item


class AnimeEpisode(models.Model):
    """Model for episodes of an anime season."""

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

    def __str__(self):
        """Return the season and episode number."""
        return self.item.__str__()

    def save(self, *args, **kwargs):
        """Save the episode instance."""
        super().save(*args, **kwargs)

        season_number = self.item.season_number
        series_with_seasons_metadata = providers.services.get_media_metadata(
            "anime_series_with_seasons",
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
                    AnimeSeason,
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
                AnimeSeason,
                fields=["status"],
            )

        if season_just_completed:
            self.related_season.related_series._handle_completed_season(
                season_number,
            )
        elif not all_watched:
            recompute_anime_series_status(self.related_season.related_series)

    def delete(self, *args, **kwargs):
        """Delete the episode instance and update parent statuses if needed."""
        season = self.related_season
        series = season.related_series
        deleted_episode_number = self.item.episode_number

        super().delete(*args, **kwargs)

        self._update_parent_statuses_after_delete(
            season,
            series,
            deleted_episode_number,
        )

    def _update_parent_statuses_after_delete(
        self,
        season,
        series,
        deleted_episode_number,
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
                AnimeSeason,
                fields=["status"],
                default_user=season.user,
            )

        recompute_anime_series_status(series)


class Manga(Media):
    """Model for manga."""

    tracker = FieldTracker()


class Anime(Media):
    """Model for anime."""

    tracker = FieldTracker()


class Movie(Media):
    """Model for movies."""

    tracker = FieldTracker()


class Game(Media):
    """Model for games."""

    tracker = FieldTracker()

    @property
    def formatted_progress(self):
        """Return progress in hours:minutes format."""
        return app.helpers.minutes_to_hhmm(self.progress)

    def increase_progress(self):
        """Increase the progress of the media by 30 minutes."""
        self.progress += 30
        self.save()
        logger.info("Changed playtime of %s to %s", self, self.formatted_progress)

    def decrease_progress(self):
        """Decrease the progress of the media by 30 minutes."""
        self.progress -= 30
        self.save()
        logger.info("Changed playtime of %s to %s", self, self.formatted_progress)


class Book(Media):
    """Model for books."""

    tracker = FieldTracker()


class Comic(Media):
    """Model for comics."""

    tracker = FieldTracker()


class BoardGame(Media):
    """Model for board games."""

    tracker = FieldTracker()
