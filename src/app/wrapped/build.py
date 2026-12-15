"""Assemble the Wrapped data for one user and year."""

import datetime as dt

from app.wrapped import totals
from app.wrapped.activities import collect
from app.wrapped.period import year_range

WRAPPED_DATA_VERSION = 1


def _one_year_earlier(moment):
    """Return ``moment`` a calendar year earlier (Feb 29 becomes Feb 28)."""
    try:
        return moment.replace(year=moment.year - 1)
    except ValueError:
        return moment.replace(year=moment.year - 1, day=28)


def build_year(user, year, now=None):
    """Return the Wrapped data dict for ``user`` and ``year``."""
    start, end, partial = year_range(year, now=now)
    acts = collect(user, start, end)

    previous_start = dt.datetime(year - 1, 1, 1, tzinfo=start.tzinfo)
    previous_end = _one_year_earlier(end) if partial else start
    previous = collect(user, previous_start, previous_end)

    return {
        "version": WRAPPED_DATA_VERSION,
        "year": year,
        "partial": partial,
        "first": totals.first(acts),
        "hours": totals.hours(acts),
        "previous_year_minutes": (totals.total_minutes(previous) if previous else None),
        "by_type": totals.by_type(acts),
        "genres": totals.genres(acts),
        "era": totals.era(acts),
    }
