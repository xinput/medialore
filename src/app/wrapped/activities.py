"""Collect the dated activities of a user's year for Wrapped.

Every later Wrapped number (hours, genres, top shows, streaks, clock) is
computed from the ``Activity`` list built here, see the "Activities in the
year" section of the yearly Wrapped design spec.
"""

import datetime as dt
from dataclasses import dataclass

from django.db.models import Q

from app.models import (
    Anime,
    AnimeEpisode,
    BoardGame,
    Book,
    Comic,
    Episode,
    Game,
    Item,
    Manga,
    MediaTypes,
    Movie,
)
from app.wrapped.period import server_timezone

MIDNIGHT = dt.time(0, 0)


@dataclass(frozen=True)
class Activity:
    """One dated thing a user watched, played or read.

    ``kind`` is one of episode, movie, anime, game, book, comic, manga or
    boardgame (TV and anime episodes are both ``episode``; ``media_type`` keeps
    the item's own type). ``units`` is episodes for flat anime, pages for
    books and 1 otherwise. ``minutes`` is ``None`` when unknown.

    ``finished`` marks an activity that comes from a row's ``end_date``
    (a finish or play) rather than from a watch or a progress gain. For games,
    flat anime and books it carries no progress (``units`` 0, ``minutes``
    ``None``); for comics, manga and board games it is the only activity
    (``units`` 1). Count finishes with ``finished``, not with ``units``, and
    leave finished activities out of runtime coverage.
    """

    kind: str
    at: dt.datetime
    item: Item
    parent_item: Item | None
    minutes: int | None
    units: int
    timed: bool
    media_type: str
    media_pk: int
    finished: bool = False


def progress_gains(media_qs, start, end):
    """Return positive progress gains in ``[start, end)`` per media row.

    Maps media pk to ``[(history_date, delta), ...]``. Each row's first history
    record is a baseline and never counts: imports create rows with lifetime
    progress, which must not land in the import year. Decreases are skipped
    but still move the baseline. One query for the whole queryset.
    """
    history = (
        media_qs.model.history.filter(
            id__in=media_qs.values("id"),
            history_date__lt=end,
        )
        .order_by("id", "history_date", "history_id")
        .values_list("id", "history_date", "progress")
    )

    gains = {}
    previous_id = None
    previous_progress = None
    for media_id, history_date, progress in history:
        if media_id != previous_id:
            previous_id = media_id
            previous_progress = progress
            continue
        if history_date >= start and progress > previous_progress:
            gains.setdefault(media_id, []).append(
                (history_date, progress - previous_progress),
            )
        previous_progress = progress
    return gains


def active_kinds(user):
    """Return the set of media type values that count for ``user``.

    TV episodes need TV enabled and anime episodes need anime series enabled
    (season types are always enabled and so are not a usable switch).
    """
    return set(user.get_active_media_types())


def collect(user, start, end):
    """Return the user's activities in ``[start, end)``, sorted by time.

    Only the user's active media types count. TV episodes need TV enabled and
    anime episodes need anime series enabled (season types are always enabled
    and so are not a usable switch).
    """
    active = active_kinds(user)
    collector = _Collector(start, end)
    in_range = Q(end_date__gte=start, end_date__lt=end)

    if MediaTypes.TV.value in active:
        collector.episodes(
            Episode.objects.filter(in_range, related_season__user=user).select_related(
                "item", "related_season__related_tv__item"
            ),
            lambda episode: episode.related_season.related_tv.item,
        )
    if MediaTypes.ANIME_SERIES.value in active:
        collector.episodes(
            AnimeEpisode.objects.filter(
                in_range, related_season__user=user
            ).select_related("item", "related_season__related_series__item"),
            lambda episode: episode.related_season.related_series.item,
        )
    if MediaTypes.MOVIE.value in active:
        for movie in Movie.objects.filter(in_range, user=user).select_related(
            "item",
        ):
            collector.add(
                "movie",
                movie.end_date,
                movie,
                minutes=movie.item.runtime_minutes,
                units=1,
            )
    for model in (Comic, Manga, BoardGame):
        kind = model.__name__.lower()
        if kind not in active:
            continue
        for media in model.objects.filter(in_range, user=user).select_related(
            "item",
        ):
            collector.add(
                kind,
                media.end_date,
                media,
                minutes=None,
                units=1,
                finished=True,
            )
    for model in (Game, Anime, Book):
        if model.__name__.lower() in active:
            collector.progress(model.objects.filter(user=user), in_range)

    return sorted(collector.activities, key=lambda activity: activity.at)


class _Collector:
    """Accumulate activities for one ``[start, end)`` range."""

    def __init__(self, start, end):
        self.start = start
        self.end = end
        self.tz = server_timezone()
        self.activities = []

    def add(
        self,
        kind,
        at,
        media,
        *,
        minutes,
        units,
        parent_item=None,
        finished=False,
    ):
        local_at = at.astimezone(self.tz)
        self.activities.append(
            Activity(
                kind=kind,
                at=local_at,
                item=media.item,
                parent_item=parent_item,
                minutes=minutes,
                units=units,
                timed=local_at.time() != MIDNIGHT,
                media_type=media.item.media_type,
                media_pk=media.pk,
                finished=finished,
            ),
        )

    def episodes(self, queryset, parent_item_of):
        """Add one activity per watched episode row (rewatches included)."""
        for episode in queryset:
            self.add(
                "episode",
                episode.end_date,
                episode,
                minutes=episode.item.runtime_minutes,
                units=1,
                parent_item=parent_item_of(episode),
            )

    def progress(self, media_qs, in_range):
        """Add progress gains and finishes of games, flat anime and books."""
        model = media_qs.model
        kind = model.__name__.lower()
        gains = progress_gains(media_qs, self.start, self.end)
        rows = media_qs.filter(Q(id__in=list(gains)) | in_range).select_related(
            "item",
        )

        for media in rows:
            runtime = media.item.runtime_minutes
            for at, delta in gains.get(media.pk, []):
                if model is Game:
                    minutes, units = delta, 1
                elif model is Anime:
                    minutes = delta * runtime if runtime is not None else None
                    units = delta
                else:
                    minutes, units = None, delta
                self.add(kind, at, media, minutes=minutes, units=units)

            if media.end_date and self.start <= media.end_date < self.end:
                self.add(
                    kind,
                    media.end_date,
                    media,
                    minutes=None,
                    units=0,
                    finished=True,
                )
