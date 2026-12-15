"""Time machine: one summary entry per earlier year, for the Wrapped story."""

from app.wrapped.build import is_empty
from app.wrapped.cache import active_years, get_year

MAX_YEARS = 10


def _minutes(data):
    return data["hours"]["minutes"] if data.get("hours") else None


def _top(data, field):
    entries = data.get(field) or []
    return entries[0] if entries else None


def _still_watching(entry, story_data):
    show = entry["top_show"]
    if not show or show.get("item_id") is None:
        return None
    for story_show in story_data.get("top_shows") or []:
        if story_show.get("item_id") == show["item_id"] and story_show["episodes"]:
            return {"kind": "still_watching", "episodes": story_show["episodes"]}
    return None


def _rewatched(entry, later):
    movie = entry["top_movie"]
    if not movie or movie.get("item_id") is None:
        return None
    for year, data in later:
        for other in data.get("top_movies") or []:
            if other.get("item_id") == movie["item_id"]:
                return {"kind": "rewatched", "year": year, "watches": other["watches"]}
    return None


def _big_year(entry, most):
    if entry["minutes"] and entry["minutes"] == most:
        return {"kind": "big_year", "minutes": entry["minutes"]}
    return None


def time_machine(user, year):
    """Return summary entries of the years before ``year``, newest first.

    Years run from the user's first active year to ``year - 1`` (the ten
    newest), built one at a time through ``get_year``; years without activity
    are skipped. Each entry carries one fact: the first of ``still_watching``,
    ``rewatched``, ``big_year`` that applies and differs from the previous
    (newer) entry's kind, else ``hours``.
    """
    years = [y for y in active_years(user) if y < year][:MAX_YEARS]
    entries = []
    datas = {}
    for past in years:
        data = get_year(user, past)
        if is_empty(data):
            continue
        datas[past] = data
        entries.append(
            {
                "year": past,
                "top_show": _top(data, "top_shows"),
                "top_movie": _top(data, "top_movies"),
                "minutes": _minutes(data),
            },
        )
    if not entries:
        return []

    story_data = get_year(user, year)
    datas[year] = story_data
    totals = [_minutes(d) for d in datas.values() if _minutes(d)]
    most = max(totals, default=None)

    previous = None
    for entry in entries:
        later = [(y, datas[y]) for y in sorted(datas) if y > entry["year"]]
        facts = (
            _still_watching(entry, story_data),
            _rewatched(entry, later),
            _big_year(entry, most),
        )
        fact = next(
            (f for f in facts if f and f["kind"] != previous),
            {"kind": "hours", "minutes": entry["minutes"]},
        )
        entry["fact"] = fact
        previous = fact["kind"]
    return entries
