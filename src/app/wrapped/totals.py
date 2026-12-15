"""Year totals for Wrapped: first, hours, by type, genres and era.

Every function is pure over a ``list[Activity]`` and returns a JSON-able
value, or ``None`` when there is too little data to show the slide.
"""

from collections import Counter, defaultdict

MIN_HOURS_MINUTES = 60
AT_LEAST_COVERAGE = 0.8
MIN_FACT_COVERAGE = 0.5
TOP_GENRES = 5
WATCH_KINDS = {"episode", "movie", "anime"}
MARKER_ONLY_KINDS = {"comic", "manga", "boardgame"}


def _watch_activities(acts):
    """Return activities that count for runtime coverage (no finish markers)."""
    return [a for a in acts if a.kind in WATCH_KINDS and not a.finished]


def _weighted_activities(acts):
    """Return activities weighted by genres and era (markers only if sole kind)."""
    return [a for a in acts if not a.finished or a.kind in MARKER_ONLY_KINDS]


def _resolved(act, field):
    """Return the item's own value for ``field``, else its parent's."""
    value = getattr(act.item, field)
    if not value and act.parent_item is not None:
        value = getattr(act.parent_item, field)
    return value


def _weight(act):
    return act.minutes or 1


def first(acts):
    """Return the earliest activity of the year."""
    if not acts:
        return None
    act = min(acts, key=lambda a: a.at)
    item = act.parent_item or act.item
    return {
        "title": item.title,
        "image": item.image,
        "media_type": act.media_type,
        "local": act.at.strftime("%Y-%m-%d %H:%M"),
        # False for date-only activities: their midnight time is not real.
        "timed": act.timed,
    }


def total_minutes(acts):
    """Return watching plus playing minutes."""
    return sum(
        a.minutes or 0 for a in acts if a.kind in WATCH_KINDS or a.kind == "game"
    )


def hours(acts):
    """Return total minutes split watching/playing, or ``None`` under 60."""
    watching = sum(a.minutes or 0 for a in acts if a.kind in WATCH_KINDS)
    playing = sum(a.minutes or 0 for a in acts if a.kind == "game")
    total = watching + playing
    if total < MIN_HOURS_MINUTES:
        return None
    watches = _watch_activities(acts)
    known = sum(1 for a in watches if a.minutes is not None)
    coverage = known / len(watches) if watches else 1.0
    return {
        "minutes": total,
        "watching": watching,
        "playing": playing,
        "coverage": coverage,
        "at_least": coverage < AT_LEAST_COVERAGE,
    }


def by_type(acts):
    """Return counts per media type, omitting zeros."""
    counts = {
        "episodes": sum(1 for a in acts if a.kind == "episode"),
        "shows": len(
            {a.parent_item for a in acts if a.kind == "episode" and a.parent_item},
        ),
        "movies": sum(1 for a in acts if a.kind == "movie"),
        "anime": len({a.media_pk for a in acts if a.kind == "anime"}),
        "games": len({a.media_pk for a in acts if a.kind == "game"}),
        "books": sum(1 for a in acts if a.kind == "book" and a.finished),
        "comics": sum(1 for a in acts if a.kind == "comic"),
        "manga": sum(1 for a in acts if a.kind == "manga"),
        "boardgames": sum(1 for a in acts if a.kind == "boardgame"),
    }
    return {key: value for key, value in counts.items() if value}


def genres(acts):
    """Return distinct genre count and the top 5 by weighted share."""
    weighted = _weighted_activities(acts)
    with_genres = [a for a in weighted if _resolved(a, "genres")]
    if not weighted or len(with_genres) / len(weighted) < MIN_FACT_COVERAGE:
        return None
    totals = defaultdict(float)
    for act in with_genres:
        names = list(dict.fromkeys(_resolved(act, "genres")))
        for name in names:
            totals[name] += _weight(act) / len(names)
    grand = sum(totals.values())
    ranked = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
    return {
        "distinct": len(totals),
        "top": [
            {"name": name, "share": value / grand}
            for name, value in ranked[:TOP_GENRES]
        ],
    }


def era(acts):
    """Return the weighted average release year and the decade split."""
    weighted = _weighted_activities(acts)
    dated = [(a, _resolved(a, "release_year")) for a in weighted]
    dated = [(a, year) for a, year in dated if year]
    if not weighted or len(dated) / len(weighted) < MIN_FACT_COVERAGE:
        return None
    grand = sum(_weight(a) for a, _ in dated)
    average = sum(_weight(a) * year for a, year in dated) / grand
    decades = Counter()
    for act, year in dated:
        decades[year // 10 * 10] += _weight(act)
    return {
        "average_year": round(average),
        "decades": [
            {"label": f"{decade}s", "share": value / grand}
            for decade, value in sorted(decades.items())
        ],
    }
