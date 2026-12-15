"""Cache Wrapped year data, with a cheap fingerprint for past years.

A past year is kept for 180 days. It is stored together with a fingerprint,
recomputed with aggregate queries on open (at most every 5 minutes), and
rebuilt when the fingerprint differs (new activity, a later edit such as a
score, or a backfill that filled in item facts). Builds run under a per-user
and year lock so parallel requests do not build the same year twice. Only the
user's active media types count, following the same rules as
:func:`app.wrapped.activities.collect`.
"""

import time
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count, F, Max, OuterRef, Q, Subquery, Sum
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
PAST_YEAR_TIMEOUT = 180 * 24 * 3600
# A past year whose fingerprint matched this recently is served unchecked.
FINGERPRINT_MEMO_SECONDS = 300
BUILD_LOCK_TIMEOUT = 120
# A request that finds the build lock taken polls ~10 s, then builds itself.
LOCK_POLL_SECONDS = 0.25
LOCK_WAIT_STEPS = 40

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


def _item_facts(item_subqueries):
    """Return fact-value aggregates over the union of Item id subqueries.

    ``[runtime count, runtime sum, release year count, items with genres,
    unchecked count]``. Values, not ``facts_checked_at``: a retry that finds
    nothing new restamps the check date and must not rebuild the year.
    """
    if not item_subqueries:
        return [0, 0, 0, 0, 0]
    condition = Q()
    for subquery in item_subqueries:
        condition |= Q(pk__in=subquery)
    stats = Item.objects.filter(condition).aggregate(
        runtimes=Count("runtime_minutes"),
        runtime_sum=Sum("runtime_minutes"),
        years=Count("release_year"),
        genres=Count("pk", filter=~Q(genres=[])),
        unchecked=Count("pk", filter=Q(facts_checked_at__isnull=True)),
    )
    return [
        stats["runtimes"],
        stats["runtime_sum"] or 0,
        stats["years"],
        stats["genres"],
        stats["unchecked"],
    ]


class _Fingerprint:
    """Accumulate the fingerprint parts across models."""

    def __init__(self):
        self.count = 0
        self.items = []
        self.scored = 0
        self.score_sum = Decimal(0)
        self.episode_history = 0
        self.episode_latest = []

    def add_items(self, item_subquery):
        """Add the items of ``item_subquery`` (a ``values("item")`` queryset)."""
        self.items.append(item_subquery)

    def add_rows(self, rows, *, count=False):
        """Add score aggregates of the media rows ``rows``.

        With ``count``, the rows also count as activities (same query).
        """
        stats = rows.aggregate(
            rows=Count("id"),
            scored=Count("score"),
            total=Sum("score"),
        )
        if count:
            self.count += stats["rows"]
        self.scored += stats["scored"]
        self.score_sum += stats["total"] or 0

    def add_episode_history(self, model, episodes):
        """Add the history of the episode rows ``episodes`` (edited watches)."""
        stats = model.history.filter(id__in=episodes.values("id")).aggregate(
            records=Count("history_id"),
            latest=Max("history_date"),
        )
        self.episode_history += stats["records"]
        self.episode_latest.append(stats["latest"])

    def result(self):
        """Return the fingerprint as a JSON-friendly list."""
        latest = [value for value in self.episode_latest if value is not None]
        return [
            self.count,
            *_item_facts(self.items),
            self.scored,
            str(self.score_sum.normalize()) if self.scored else "0",
            self.episode_history,
            max(latest).isoformat() if latest else None,
        ]


def fingerprint(user, year):
    """Return the fingerprint list of ``user``'s ``year``.

    ``[activity count, runtime count, runtime sum, release year count, items
    with genres, unchecked items, scored rows, score sum, episode history
    records, latest episode history date]``.

    Built from aggregate queries only (never ``collect()``). The activity count
    is an upper bound proxy: episode rows and finishes in the year plus history
    records in the year of games, flat anime and books. Item facts are value
    aggregates over the involved items, so a retry that only restamps
    ``facts_checked_at`` does not rebuild the year.

    The spec fingerprints the max ``history_date`` of every row with activity
    in the year. That is deliberately replaced by score aggregates over those
    rows (including the show and season rows of watched episodes) plus the
    history of the year's episode rows: a long-running show or book keeps
    getting history records while it is in progress, and those must not
    rebuild every earlier year it was active in. A score edit or a moved
    episode watch still does.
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
        fp.add_episode_history(episode_model, episodes)
        season_ids = episodes.values("related_season")
        series_field = "related_tv" if series_model is TV else "related_series"
        seasons = season_model.objects.filter(id__in=season_ids)
        series = series_model.objects.filter(id__in=seasons.values(series_field))
        fp.add_items(episodes.values("item"))
        fp.add_items(series.values("item"))
        fp.add_rows(seasons)
        fp.add_rows(series)

    for model, media_type in FINISH_ONLY:
        if media_type not in active:
            continue
        rows = model.objects.filter(in_range, user=user)
        fp.add_rows(rows, count=True)
        fp.add_items(rows.values("item"))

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
        fp.add_rows(rows)
        fp.add_items(rows.values("item"))

    return fp.result()


def _minutes(data):
    """Return a year's hours slide minutes, or ``None`` without one."""
    hours = data.get("hours")
    return hours["minutes"] if hours else None


def _no_previous():
    return None


def _build_once(key, ready, build):
    """Return ``build()``, run under a per-key lock.

    When another request holds the lock, poll for the entry it is building
    (``ready(cache.get(key))`` returns the data once usable) and fall back to
    an own build after about 10 seconds.
    """
    lock_key = f"{key}:lock"
    if not cache.add(lock_key, 1, timeout=BUILD_LOCK_TIMEOUT):
        for _ in range(LOCK_WAIT_STEPS):
            time.sleep(LOCK_POLL_SECONDS)
            data = ready(cache.get(key))
            if data is not None:
                return data
        return build()
    try:
        return build()
    finally:
        cache.delete(lock_key)


def _finished_entry(stored):
    """Return whether ``stored`` is a past-year entry of the current shape."""
    return (
        isinstance(stored, dict)
        and isinstance(stored.get("data"), dict)
        and stored["data"].get("partial") is False
    )


def _matching(stored, current):
    """Return the stored data when its fingerprint is ``current``, else None."""
    if _finished_entry(stored) and stored.get("fingerprint") == current:
        return stored["data"]
    return None


def _past_year(user, year, previous_minutes):
    """Return a finished year's data, rebuilt when its fingerprint changed.

    A fingerprint that matched within ``FINGERPRINT_MEMO_SECONDS`` is trusted
    without recomputing it, so a time machine opened twice in a row costs no
    aggregate queries.
    """
    key = cache_key(user, year)
    stored = cache.get(key)
    if (
        _finished_entry(stored)
        and time.time() - stored.get("checked_at", 0) < FINGERPRINT_MEMO_SECONDS
    ):
        return stored["data"]

    current = fingerprint(user, year)
    data = _matching(stored, current)
    if data is not None:
        cache.set(
            key,
            {**stored, "checked_at": time.time()},
            timeout=PAST_YEAR_TIMEOUT,
        )
        return data

    def build():
        data = build_year(user, year, previous_minutes=previous_minutes)
        cache.set(
            key,
            {"fingerprint": current, "data": data, "checked_at": time.time()},
            timeout=PAST_YEAR_TIMEOUT,
        )
        return data

    return _build_once(key, lambda entry: _matching(entry, current), build)


def get_year(user, year):
    """Return the Wrapped data of ``user`` for ``year``, building it if needed.

    A finished year's ``previous_year_minutes`` is read from last year's
    cached data on every call, so it follows later changes to last year.
    """
    key = cache_key(user, year)
    _, _, partial = year_range(year)

    if partial:
        # Own key: once the year ends the old entry must never be read as a
        # finished year (different shape, ``partial`` data).
        key = f"{key}:partial"
        data = cache.get(key)
        if data is None:

            def build():
                data = build_year(user, year)
                cache.set(key, data, timeout=CURRENT_YEAR_TIMEOUT)
                return data

            data = _build_once(key, lambda entry: entry, build)
        return data

    # Last year is built without its own previous minutes (one level only).
    previous = _minutes(_past_year(user, year - 1, _no_previous))
    data = _past_year(user, year, lambda: previous)
    if data["previous_year_minutes"] != previous:
        data = {**data, "previous_year_minutes": previous}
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
            # A row's first history record is a baseline (an import or the
            # entry's creation), never gained progress: skip it.
            baseline = (
                model.history.filter(id=OuterRef("id"))
                .order_by("history_date")
                .values("history_date")[:1]
            )
            collect_years(
                model.history.filter(id__in=own.values("id"))
                .annotate(baseline=Subquery(baseline))
                .filter(history_date__gt=F("baseline")),
                "history_date",
            )

    current = timezone.localdate().year
    return sorted(
        (year for year in years if year and MIN_YEAR <= year <= current),
        reverse=True,
    )
