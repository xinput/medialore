"""Cross-media-type queries: MediaManager and BasicMedia, its entry point."""

from django.apps import apps
from django.db import models
from django.db.models import (
    Count,
    F,
    Prefetch,
    Window,
)
from django.db.models.functions import Coalesce, RowNumber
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
        """Return one page of recently_watched_entries as {items, total}.

        Same entries, order and annotations as slicing
        recently_watched_entries, without loading the whole history: each
        source (watched episodes per season type, deduped rows per other
        type) only fetches its newest offset+limit rows (plus any rows
        tying the last one) as lightweight values, the merged window is
        picked from those, and only the page's own media get loaded,
        prefetched and annotated. total comes from COUNT queries.
        """
        media_types = self._recently_watched_media_types(user, excluded_media_types)
        window_end = offset + items_limit

        candidates = []
        total = 0
        for type_index, media_type in enumerate(media_types):
            if media_type in SEASON_MEDIA_TYPES:
                rows, count = self._recently_watched_episode_candidates(
                    user,
                    media_type,
                    window_end,
                )
            else:
                rows, count = self._recently_watched_media_candidates(
                    user,
                    media_type,
                    window_end,
                )
            total += count
            candidates.extend((type_index, media_type, row) for row in rows)

        # Same key as recently_watched_entries' sort, then the order that
        # sort's stability preserves there: media type, then the
        # media_list's item order, then a season's episode order.
        candidates.sort(
            key=lambda candidate: (
                -timezone.datetime.timestamp(candidate[2]["watched_at"]),
                candidate[2]["title"].lower(),
                candidate[0],
                candidate[2]["item_id"],
                candidate[2].get("episode_number", 0),
                -timezone.datetime.timestamp(
                    candidate[2].get("episode_created_at", candidate[2]["watched_at"]),
                ),
                candidate[2].get("episode_id", 0),
            ),
        )
        page = candidates[offset:window_end]
        return {
            "items": self._build_recently_watched_page(user, page),
            "total": total,
        }

    def _recently_watched_media_types(self, user, excluded_media_types):
        """Return the media types recently watched lists are built from."""
        media_types = self._get_media_types_to_process(user, specific_media_type=None)
        if excluded_media_types is not None:
            media_types = [
                media_type
                for media_type in media_types
                if media_type not in excluded_media_types
            ]
        return media_types

    def _deduped_media_ids(self, user, media_type):
        """Return the pks get_media_list(status ALL) keeps, as a subquery."""
        return self.get_media_list(
            user=user,
            media_type=media_type,
            status_filter=users.models.MediaStatusChoices.ALL,
            sort_filter=None,
        ).values("pk")

    def _recently_watched_episodes(self, user, season_type):
        """Return the watched episodes recently_watched_entries expands.

        Those are the episodes with an end_date of the seasons
        get_media_list keeps whose progress is above 0. progress is a
        Python rollup that is only 0 when the season's leading episode is
        episode 0, so only seasons with an episode 0 get checked in Python.
        """
        season_model = apps.get_model(app_label="app", model_name=season_type)
        episode_model = season_model._meta.get_field("episodes").related_model
        season_ids = self._deduped_media_ids(user, season_type)
        suspects = (
            season_model.objects.filter(
                pk__in=season_ids,
                episodes__item__episode_number=0,
            )
            .distinct()
            .prefetch_related(
                Prefetch(
                    "episodes",
                    queryset=episode_model.objects.select_related("item"),
                ),
            )
        )
        no_progress = [season.pk for season in suspects if not season.progress > 0]
        return episode_model.objects.filter(
            related_season_id__in=season_ids,
            end_date__isnull=False,
        ).exclude(related_season_id__in=no_progress)

    @staticmethod
    def _newest_rows(queryset, field, window_end):
        """Return rows within the newest window_end by field, plus ties."""
        if window_end <= 0:
            return queryset.none()
        cutoff = (
            queryset.order_by(F(field).desc())
            .values_list(field, flat=True)[window_end - 1 : window_end]
            .first()
        )
        if cutoff is None:
            return queryset
        return queryset.filter(**{f"{field}__gte": cutoff})

    def _recently_watched_episode_candidates(self, user, season_type, window_end):
        """Return (newest watched episode rows, watched episode count)."""
        episodes = self._recently_watched_episodes(user, season_type)
        rows = [
            {
                "watched_at": row["end_date"],
                "title": row["related_season__item__title"],
                "item_id": row["related_season__item_id"],
                "season_id": row["related_season_id"],
                "episode_id": row["pk"],
                "episode_item_id": row["item_id"],
                "episode_number": row["item__episode_number"],
                "episode_created_at": row["created_at"],
            }
            for row in self._newest_rows(episodes, "end_date", window_end).values(
                "pk",
                "end_date",
                "created_at",
                "item_id",
                "item__episode_number",
                "related_season_id",
                "related_season__item_id",
                "related_season__item__title",
            )
        ]
        return rows, episodes.count()

    def _recently_watched_media_candidates(self, user, media_type, window_end):
        """Return (newest engaged rows, engaged row count) of one media type.

        Dedupes first, then applies progress>0 to the kept row, as
        recently_watched_entries does (a filter next to the window filter
        would run before the dedupe instead).
        """
        model = apps.get_model(app_label="app", model_name=media_type)
        media = model.objects.filter(
            pk__in=self._deduped_media_ids(user, media_type),
            progress__gt=0,
        ).annotate(
            # progressed_at is a MonitorField, so the type needs spelling out.
            recently_watched_at=Coalesce(
                "end_date",
                "progressed_at",
                "created_at",
                output_field=models.DateTimeField(),
            ),
        )
        rows = [
            {
                "watched_at": row["recently_watched_at"],
                "title": row["item__title"],
                "item_id": row["item_id"],
                "media_id": row["pk"],
            }
            for row in self._newest_rows(
                media,
                "recently_watched_at",
                window_end,
            ).values("pk", "item_id", "item__title", "recently_watched_at")
        ]
        return rows, media.count()

    def _build_recently_watched_page(self, user, page):
        """Load, wrap and annotate the media of one recently watched page."""
        item_ids_by_type = {}
        for _type_index, media_type, row in page:
            item_ids_by_type.setdefault(media_type, set()).add(row["item_id"])

        media_by_pk = {}
        first_play = {}
        for media_type, item_ids in item_ids_by_type.items():
            # Filtering whole items keeps get_media_list's per-item window
            # (and so its row pick and repeats count) intact.
            media_list = list(
                self.get_media_list(
                    user=user,
                    media_type=media_type,
                    status_filter=users.models.MediaStatusChoices.ALL,
                    sort_filter=None,
                ).filter(item_id__in=item_ids),
            )
            self.annotate_max_progress(media_list, media_type)
            media_by_pk.update(
                {(media_type, media.pk): media for media in media_list},
            )
            if media_type in SEASON_MEDIA_TYPES:
                first_play.update(
                    self._first_plays(
                        user,
                        media_type,
                        {
                            row["episode_item_id"]
                            for _index, row_type, row in page
                            if row_type == media_type
                        },
                    ),
                )

        entries = []
        for _type_index, media_type, row in page:
            if media_type not in SEASON_MEDIA_TYPES:
                entries.append(media_by_pk[(media_type, row["media_id"])])
                continue
            season = media_by_pk[(media_type, row["season_id"])]
            episode = next(
                episode
                for episode in season.episodes.all()
                if episode.pk == row["episode_id"]
            )
            entries.append(
                RecentlyWatchedEpisodeEntry(
                    season,
                    episode,
                    is_repeat=first_play[(media_type, episode.item_id)] != episode.pk,
                ),
            )

        self._annotate_next_event(entries)
        return entries

    def _first_plays(self, user, season_type, episode_item_ids):
        """Map (season_type, episode item) to the pk of its first play.

        The first play is the earliest (end_date, pk) among all watched
        episodes, same as _expand_recently_watched_episodes.
        """
        first = {}
        plays = (
            self._recently_watched_episodes(user, season_type)
            .filter(item_id__in=episode_item_ids)
            .values_list("item_id", "end_date", "pk")
        )
        for item_id, end_date, pk in plays:
            key = (season_type, item_id)
            if key not in first or (end_date, pk) < first[key]:
                first[key] = (end_date, pk)
        return {key: pk for key, (_end_date, pk) in first.items()}

    def recently_watched_entries(self, user, *, excluded_media_types=None):
        """Get a single flat, cross-media-type "recently watched" list.

        Unlike get_home_status_flat, this ignores status entirely (any
        status qualifies, filtered by progress>0 instead) and sorts by
        end_date descending (falling back to progressed_at/created_at for
        rows with no end_date yet, e.g. a partially-watched in-progress
        item) rather than the user's chosen sort_by.

        Episode-level expansion (see _expand_recently_watched_episodes)
        means this list can run into the thousands. The Timeline page
        builds it in full and pages it by month (see app.timeline);
        get_recently_watched returns one offset window of it without
        building the rest.
        """
        media_types = self._recently_watched_media_types(user, excluded_media_types)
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
        # Fetch first: annotating the queryset and then calling .get() would
        # clone it and return a fresh instance without max_progress.
        media = queryset.get()
        self.annotate_max_progress([media], media_type)

        return media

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
