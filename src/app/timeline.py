"""Timeline page: everything watched, grouped by month."""

import datetime
from dataclasses import dataclass, field
from itertools import groupby

from django.utils import timezone

from app.models import MediaTypes
from app.models.queries import RecentlyWatchedEpisodeEntry


def watched_at(entry):
    """Return the moment an entry counts as watched (its sort key)."""
    return entry.end_date or entry.progressed_at or entry.created_at


@dataclass
class TimelineMonth:
    """One month of the timeline, newest entry first."""

    start: datetime.date
    entries: list = field(default_factory=list)

    @property
    def items(self):
        """Return the entries; home_grid.html reads a media_list's .items."""
        return self.entries

    @property
    def key(self):
        """Return the month as YYYY-MM, the page's ?month= value."""
        return self.start.strftime("%Y-%m")

    @property
    def episode_count(self):
        """Return how many single episodes were watched this month."""
        return sum(_episode_total(entry) for entry in self.entries)

    @property
    def movie_count(self):
        """Return how many movies were watched this month."""
        return sum(
            1
            for entry in self.entries
            if entry.item.media_type == MediaTypes.MOVIE.value
        )

    @property
    def watched_count(self):
        """Return every watch this month, counting each episode of a run."""
        return sum(_episode_total(entry) or 1 for entry in self.entries)


def _episode_total(entry):
    if isinstance(entry, EpisodeRun):
        return entry.run_count
    if isinstance(entry, RecentlyWatchedEpisodeEntry):
        return 1
    return 0


def group_by_month(entries):
    """Split entries (sorted newest first) into TimelineMonths."""

    def month_of(entry):
        day = timezone.localdate(watched_at(entry))
        return datetime.date(day.year, day.month, 1)

    return [
        TimelineMonth(start, list(month_entries))
        for start, month_entries in groupby(entries, key=month_of)
    ]


def find_month(months, key):
    """Return the index of the month to show for a ?month=YYYY-MM value.

    A month with nothing watched falls through to the next older one, so
    a hand-typed or stale URL still lands somewhere sensible.
    """
    try:
        year, month = (int(part) for part in (key or "").split("-"))
        wanted = datetime.date(year, month, 1)
    except ValueError:
        return 0
    for index, candidate in enumerate(months):
        if candidate.start <= wanted:
            return index
    return max(len(months) - 1, 0)


class EpisodeRun:
    """Back-to-back episodes of one show, shown as a single card.

    Delegates to the newest episode entry, so the card keeps that
    episode's still, link and menu.
    """

    def __init__(self, entries):
        """Store the run's episode entries, newest first."""
        self.entries = entries

    def __getattr__(self, name):
        """Delegate everything else to the newest episode entry."""
        return getattr(self.entries[0], name)

    @property
    def run_count(self):
        """Return how many episodes the run holds."""
        return len(self.entries)

    @property
    def run_first(self):
        """Return the first episode watched in the run."""
        return self.entries[-1]

    @property
    def run_started_at(self):
        """Return when the first episode of the run was watched."""
        return watched_at(self.entries[-1])


def _show_key(entry):
    if not isinstance(entry, RecentlyWatchedEpisodeEntry):
        return None
    # Seasons of one show share the show's media_id
    return (entry.item.media_type, entry.item.source, entry.item.media_id)


def collapse_runs(entries):
    """Merge back-to-back episodes of the same show into EpisodeRuns.

    Only neighbours merge: a movie or another show in between starts a
    new card, so the order of the timeline stays true. A single episode
    stays a plain entry.
    """
    collapsed = []
    for key, group in groupby(entries, key=_show_key):
        run = list(group)
        if key is None or len(run) == 1:
            collapsed.extend(run)
        else:
            collapsed.append(EpisodeRun(run))
    return collapsed
