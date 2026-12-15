"""Wrapped highlights: shows, movies, games and books, binge, streak, clock.

Like ``totals``, every list/dict here is JSON-able and ``None`` (or an empty
list) means there is too little data to show the slide. Day keys are local
dates (``act.at`` is already in the server timezone).
"""

from collections import Counter, defaultdict

from django.db.models import Min

from app.models import (
    TV,
    AnimeEpisode,
    AnimeSeries,
    BoardGame,
    Book,
    Comic,
    Episode,
    Game,
    Manga,
    Movie,
)
from app.models import Anime as FlatAnime
from app.statistics import calculate_streaks
from app.wrapped.period import server_timezone

TOP_SHOWS = 5
FACT_SHOWS = 3
TOP_MOVIES = 5
TOP_RATED = 5
BINGE_FACT_EPISODES = 5
STREAK_FACT_DAYS = 4
MIN_BINGE_DAY = 3
MIN_STREAK_DAYS = 2
MIN_TIMED = 30
LATE_HOURS = {20, 21, 22, 23, 0, 1, 2, 3}

SCORED_MODELS = {
    "movie": Movie,
    "game": Game,
    "book": Book,
    "comic": Comic,
    "manga": Manga,
    "boardgame": BoardGame,
    "anime": FlatAnime,
}


def _longest_run(days):
    """Return the longest run of consecutive days in an iterable of dates."""
    days = set(days)
    if not days:
        return 0
    counts = dict.fromkeys(days, 1)
    return calculate_streaks(counts, max(days))[1]


def _first_watches(user, items):
    """Return ``{item_id: local first-ever episode watch}`` for show items."""
    tz = server_timezone()
    firsts = {}
    for model, link, media_type in (
        (Episode, "related_season__related_tv__item_id", "tv"),
        (AnimeEpisode, "related_season__related_series__item_id", "animeseries"),
    ):
        ids = [i.pk for i in items if i.media_type == media_type]
        if not ids:
            continue
        rows = (
            model.objects.filter(
                related_season__user=user,
                end_date__isnull=False,
                **{f"{link}__in": ids},
            )
            .values(link)
            .annotate(first=Min("end_date"))
        )
        for row in rows:
            firsts[row[link]] = row["first"].astimezone(tz)
    return firsts


def _show_fact(episodes, started_at, year):
    """Return the first fact that applies to one show's episode activities."""
    per_day = Counter(a.at.date() for a in episodes)
    binge_date, binge_count = min(
        per_day.items(),
        key=lambda pair: (-pair[1], pair[0]),
    )
    if binge_count >= BINGE_FACT_EPISODES:
        return {
            "kind": "binge",
            "value": binge_count,
            "date": binge_date.isoformat(),
        }
    run = _longest_run(per_day)
    if run >= STREAK_FACT_DAYS:
        return {"kind": "streak", "value": run}
    if started_at and started_at.year == year and started_at.month > 1:
        return {
            "kind": "started",
            "value": len(episodes),
            "month": started_at.month,
        }
    return {"kind": "total", "value": len(episodes)}


def top_shows(acts, user):
    """Return the top 5 series by episodes, with a fact on the first 3."""
    by_show = defaultdict(list)
    for act in acts:
        if act.kind == "episode" and act.parent_item is not None:
            by_show[act.parent_item].append(act)
    if not by_show:
        return []
    ranked = sorted(
        by_show.items(),
        key=lambda pair: (
            -len(pair[1]),
            -sum(a.minutes or 0 for a in pair[1]),
            pair[0].title,
        ),
    )[:TOP_SHOWS]

    year = ranked[0][1][0].at.year
    firsts = _first_watches(user, [show for show, _ in ranked[:FACT_SHOWS]])

    result = []
    for index, (show, episodes) in enumerate(ranked):
        entry = {
            "item_id": show.pk,
            "title": show.title,
            "image": show.image,
            "episodes": len(episodes),
            "minutes": sum(a.minutes or 0 for a in episodes),
        }
        if index < FACT_SHOWS:
            entry["fact"] = _show_fact(episodes, firsts.get(show.pk), year)
        result.append(entry)
    return result


def top_movies(acts):
    """Return up to 5 movies by watches, then score, with rewatch counts."""
    by_item = defaultdict(list)
    for act in acts:
        if act.kind == "movie":
            by_item[act.item].append(act)
    if not by_item:
        return []
    pks = [a.media_pk for movie_acts in by_item.values() for a in movie_acts]
    scores = dict(Movie.objects.filter(pk__in=pks).values_list("pk", "score"))

    rows = []
    for item, movie_acts in by_item.items():
        # Score 0 is a real score; only None means unscored.
        known = [
            scores[a.media_pk] for a in movie_acts if scores.get(a.media_pk) is not None
        ]
        score = float(max(known)) if known else None
        rows.append((item, len(movie_acts), score))
    rows.sort(
        key=lambda r: (-r[1], r[2] is None, -(r[2] or 0), r[0].title),
    )
    return [
        {
            "item_id": item.pk,
            "title": item.title,
            "image": item.image,
            "watches": watches,
            "rewatches": watches - 1,
            "score": score,
        }
        for item, watches, score in rows[:TOP_MOVIES]
    ]


def games_books(acts):
    """Return top game, games played, books finished and pages read."""
    games = [a for a in acts if a.kind == "game"]
    books = [a for a in acts if a.kind == "book"]
    if not games and not books:
        return None
    minutes = Counter()
    first_item = {}
    for act in games:
        minutes[act.media_pk] += act.minutes or 0
        first_item.setdefault(act.media_pk, act.item)
    top_game = None
    if minutes:
        pk, total = max(
            minutes.items(),
            key=lambda pair: (pair[1], first_item[pair[0]].title),
        )
        if total > 0:
            item = first_item[pk]
            top_game = {"title": item.title, "image": item.image, "minutes": total}
    return {
        "top_game": top_game,
        "games": len(minutes),
        "books_finished": sum(1 for a in books if a.finished),
        "pages": sum(a.units for a in books if not a.finished),
    }


def binge_day(acts):
    """Return the local day with the most episodes (at least 3)."""
    per_day = Counter(a.at.date() for a in acts if a.kind == "episode")
    if not per_day:
        return None
    day, count = min(per_day.items(), key=lambda pair: (-pair[1], pair[0]))
    if count < MIN_BINGE_DAY:
        return None
    return {"date": day.isoformat(), "episodes": count}


def streak(acts, end):
    """Return the longest run of days with any activity (at least 2)."""
    counts = Counter(a.at.date() for a in acts)
    if not counts:
        return None
    _, longest = calculate_streaks(counts, end)
    if longest < MIN_STREAK_DAYS:
        return None
    return {"days": longest}


def clock(acts):
    """Return hourly counts of timed activities (at least 30)."""
    timed = [a for a in acts if a.timed and not a.finished]
    if len(timed) < MIN_TIMED:
        return None
    counts = Counter(a.at.hour for a in timed)
    hours = [counts.get(hour, 0) for hour in range(24)]
    late = sum(counts.get(hour, 0) for hour in LATE_HOURS)
    return {
        "hours": hours,
        "peak_hour": hours.index(max(hours)),
        "late_share": late / len(timed),
    }


def _scored_rows(user, acts):
    """Yield scored media rows (with item) behind the year's activities."""
    pks = defaultdict(set)
    shows = defaultdict(set)
    for act in acts:
        if act.kind == "episode":
            if act.parent_item is not None:
                shows[act.parent_item.media_type].add(act.parent_item.pk)
        else:
            pks[act.kind].add(act.media_pk)
    for kind, ids in pks.items():
        yield from (
            SCORED_MODELS[kind]
            .objects.filter(user=user, pk__in=ids, score__isnull=False)
            .select_related("item")
        )
    for media_type, model in (("tv", TV), ("animeseries", AnimeSeries)):
        if shows.get(media_type):
            yield from model.objects.filter(
                user=user,
                item_id__in=shows[media_type],
                score__isnull=False,
            ).select_related("item")


def top_rated(user, acts):
    """Return up to 5 scored items that had activity in the year."""
    best = {}
    for row in _scored_rows(user, acts):
        if row.item_id not in best or row.score > best[row.item_id].score:
            best[row.item_id] = row
    ranked = sorted(best.values(), key=lambda r: (-r.score, r.item.title))
    return [
        {
            "title": row.item.title,
            "image": row.item.image,
            "score": float(row.score),
            "media_type": row.item.media_type,
        }
        for row in ranked[:TOP_RATED]
    ]


def summary(year):
    """Return the closing slide's headline numbers from the year dict."""
    hours = year.get("hours")
    genres = year.get("genres")
    shows = year.get("top_shows") or []
    movies = year.get("top_movies") or []
    books = year.get("games_books")
    top_game = books["top_game"] if books else None
    return {
        "minutes": hours["minutes"] if hours else None,
        "top_genre": genres["top"][0]["name"] if genres and genres["top"] else None,
        "top_show": shows[0]["title"] if shows else None,
        "top_movie": movies[0]["title"] if movies else None,
        "top_game": top_game["title"] if top_game else None,
    }
