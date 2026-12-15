"""Assemble the Wrapped data for one user and year."""

import datetime as dt

from app.wrapped import highlights, totals
from app.wrapped.activities import collect
from app.wrapped.period import year_range

WRAPPED_DATA_VERSION = 2


def is_empty(data):
    """Return whether a year's data has no activity at all."""
    return not data["by_type"] and data["first"] is None


def _one_year_earlier(moment):
    """Return ``moment`` a calendar year earlier (Feb 29 becomes Feb 28)."""
    try:
        return moment.replace(year=moment.year - 1)
    except ValueError:
        return moment.replace(year=moment.year - 1, day=28)


def build_year(user, year, now=None, previous_minutes=None):
    """Return the Wrapped data dict for ``user`` and ``year``.

    The partial current year compares against the same span of last year.
    A finished year takes last year's minutes from ``previous_minutes()``
    when given (the cache passes last year's cached hours), else it collects
    the whole previous year.
    """
    start, end, partial = year_range(year, now=now)
    acts = collect(user, start, end)

    if not partial and previous_minutes is not None:
        previous_year_minutes = previous_minutes()
    else:
        previous_start = dt.datetime(year - 1, 1, 1, tzinfo=start.tzinfo)
        previous_end = _one_year_earlier(end) if partial else start
        previous = collect(user, previous_start, previous_end)
        previous_year_minutes = totals.total_minutes(previous) if previous else None

    last_day = (end - dt.timedelta(seconds=1)).date()
    data = {
        "version": WRAPPED_DATA_VERSION,
        "year": year,
        "partial": partial,
        "first": totals.first(acts),
        "hours": totals.hours(acts),
        "previous_year_minutes": previous_year_minutes,
        "by_type": totals.by_type(acts),
        "genres": totals.genres(acts),
        "era": totals.era(acts),
        "top_shows": highlights.top_shows(acts, user),
        "top_movies": highlights.top_movies(acts),
        "games_books": highlights.games_books(acts),
        "binge_day": highlights.binge_day(acts),
        "streak": highlights.streak(acts, last_day),
        "clock": highlights.clock(acts),
        "top_rated": highlights.top_rated(user, acts),
    }
    data["summary"] = highlights.summary(data)
    return data
