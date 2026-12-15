"""Cache Wrapped year data, with a cheap fingerprint for past years.

A past year never expires on its own. It is stored together with a
fingerprint, recomputed with aggregate queries on every open, and rebuilt when
the fingerprint differs (new activity, a later edit such as a score, or a
backfill that filled in item facts). Only the user's active media types count,
following the same rules as :func:`app.wrapped.activities.collect`.
"""

from django.core.cache import cache
from django.db.models import Count, Max, Q
from django.db.models.functions import ExtractYear
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    BoardGame,
    Book,
    Comic,
    Episode,
    Game,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Season,
)
from app.wrapped.activities import active_kinds
from app.wrapped.build import WRAPPED_DATA_VERSION, build_year
from app.wrapped.period import server_timezone, year_range

CURRENT_YEAR_TIMEOUT = 6 * 3600

# (model, media type) pairs whose rows are dated by ``end_date`` alone.
FINISH_ONLY = (
    (Movie, MediaTypes.MOVIE.value),
    (Comic, MediaTypes.COMIC.value),
    (Manga, MediaTypes.MANGA.value),
    (BoardGame, MediaTypes.BOARDGAME.value),
)
# Rows that also get activity from history progress gains.
PROGRESSING = (
    (Game, MediaTypes.GAME.value),
    (Anime, MediaTypes.ANIME.value),
    (Book, MediaTypes.BOOK.value),
)
MIN_YEAR = 1900


def cache_key(user, year):
    """Return the cache key of a user's Wrapped year."""
    return f"wrapped:v{WRAPPED_DATA_VERSION}:{user.pk}:{year}"


def _facts(items):
    """Return ``(max facts_checked_at, unchecked count)`` over an Item queryset."""
    stats = items.aggregate(
        latest=Max("facts_checked_at"),
        unchecked=Count("pk", filter=Q(facts_checked_at__isnull=True)),
    )
    return stats["latest"], stats["unchecked"]


class _Fingerprint:
    """Accumulate the four fingerprint parts across models."""

    def __init__(self):
        self.count = 0
        self.history = []
        self.facts = []
        self.unchecked = 0

    def add_history(self, model, ids):
        """Add the latest history date of the rows ``ids`` (any date)."""
        latest = model.history.filter(id__in=ids).aggregate(
            latest=Max("history_date"),
        )["latest"]
        self.history.append(latest)

    def add_items(self, item_ids):
        """Add facts state of the items ``item_ids``."""
        latest, unchecked = _facts(Item.objects.filter(pk__in=item_ids))
        self.facts.append(latest)
        self.unchecked += unchecked

    def result(self):
        """Return the fingerprint as a JSON-friendly list."""

        def newest(values):
            values = [value for value in values if value is not None]
            return max(values).isoformat() if values else None

        return [
            self.count,
            newest(self.history),
            newest(self.facts),
            self.unchecked,
        ]


def fingerprint(user, year):
    """Return ``[activity_count, max_history_date, max_facts_checked_at, unchecked]``.

    Built from aggregate queries only (never ``collect()``). The activity count
    is an upper bound proxy: episode rows and finishes in the year plus history
    records in the year of games, flat anime and books. The history date covers
    every history record of the rows with activity in the year, so later edits
    such as scores also change it, including the show and season rows of
    watched episodes.
    """
    start, end, _ = year_range(year)
    active = active_kinds(user)
    in_range = Q(end_date__gte=start, end_date__lt=end)
    fp = _Fingerprint()

    for episode_model, season_model, series_model in (
        (Episode, Season, TV),
        (AnimeEpisode, AnimeSeason, AnimeSeries),
    ):
        series_type = (
            MediaTypes.TV.value if series_model is TV else MediaTypes.ANIME_SERIES.value
        )
        if series_type not in active:
            continue
        episodes = episode_model.objects.filter(
            in_range,
            related_season__user=user,
        )
        fp.count += episodes.count()
        season_ids = episodes.values("related_season")
        series_field = "related_tv" if series_model is TV else "related_series"
        series_ids = season_model.objects.filter(id__in=season_ids).values(
            series_field,
        )
        fp.add_items(
            set(episodes.values_list("item", flat=True))
            | set(
                series_model.objects.filter(id__in=series_ids).values_list(
                    "item",
                    flat=True,
                ),
            ),
        )
        fp.add_history(season_model, season_ids)
        fp.add_history(series_model, series_ids)

    for model, media_type in FINISH_ONLY:
        if media_type not in active:
            continue
        rows = model.objects.filter(in_range, user=user)
        fp.count += rows.count()
        fp.add_items(rows.values_list("item", flat=True))
        fp.add_history(model, rows.values("id"))

    for model, media_type in PROGRESSING:
        if media_type not in active:
            continue
        own = model.objects.filter(user=user)
        gained = model.history.filter(
            id__in=own.values("id"),
            history_date__gte=start,
            history_date__lt=end,
        )
        fp.count += own.filter(in_range).count() + gained.count()
        rows = own.filter(Q(in_range) | Q(id__in=gained.values("id")))
        fp.add_items(rows.values_list("item", flat=True))
        fp.add_history(model, rows.values("id"))

    return fp.result()


def get_year(user, year):
    """Return the Wrapped data of ``user`` for ``year``, building it if needed."""
    key = cache_key(user, year)
    _, _, partial = year_range(year)

    if partial:
        # Own key: once the year ends the old entry must never be read as a
        # finished year (different shape, ``partial`` data).
        key = f"{key}:partial"
        data = cache.get(key)
        if data is None:
            data = build_year(user, year)
            cache.set(key, data, timeout=CURRENT_YEAR_TIMEOUT)
        return data

    current = fingerprint(user, year)
    stored = cache.get(key)
    if (
        isinstance(stored, dict)
        and stored.get("fingerprint") == current
        and stored.get("data", {}).get("partial") is False
    ):
        return stored["data"]
    data = build_year(user, year)
    cache.set(key, {"fingerprint": current, "data": data}, timeout=None)
    return data


def active_years(user):
    """Return the years (server timezone) with any activity, newest first."""
    tz = server_timezone()
    active = active_kinds(user)
    years = set()

    def collect_years(queryset, field):
        years.update(
            queryset.annotate(year=ExtractYear(field, tzinfo=tz))
            .order_by()
            .values_list("year", flat=True)
            .distinct(),
        )

    for episode_model, series_type in (
        (Episode, MediaTypes.TV.value),
        (AnimeEpisode, MediaTypes.ANIME_SERIES.value),
    ):
        if series_type in active:
            collect_years(
                episode_model.objects.filter(
                    related_season__user=user,
                    end_date__isnull=False,
                ),
                "end_date",
            )
    progressing = {model for model, _ in PROGRESSING}
    for model, media_type in (*FINISH_ONLY, *PROGRESSING):
        if media_type not in active:
            continue
        own = model.objects.filter(user=user)
        collect_years(own.filter(end_date__isnull=False), "end_date")
        if model in progressing:
            collect_years(
                model.history.filter(id__in=own.values("id")),
                "history_date",
            )

    current = timezone.localdate().year
    return sorted(
        (year for year in years if year and MIN_YEAR <= year <= current),
        reverse=True,
    )
