"""Watch state the Silo Medialore plugin imports into Silo.

The plugin reads it with GET /webhook/silo/<token>/state?kind=<kind>, one
page at a time:

    kind    "watched": movies and episodes with at least one finished play.
            "progress": titles stopped part way, with the resume point.
    page    the "next_page" of the previous answer; omitted for the first page.
    limit   the most items to return, 1 to MAX_LIMIT.

The answer:

    {
      "items": [
        {
          "key": "movie:tmdb:603",          stable per title
          "type": "movie" | "episode",
          "title": "The Matrix", "year": 1999,
          "ids": {"tmdb": "603"},           a movie's own ids
          "series": {"ids": {"tmdb": "1668"}},   episode only
          "season": 1, "episode": 1,             episode only
          "watched": {"play_count": 2, "last_watched_at": "…"},   kind=watched
          "progress": {"percent": 42.5, "paused_at": "…"}         kind=progress
        }
      ],
      "next_page": "…" or null
    }

Every traversal lists the whole state, so the plugin reports it as a delta:
Silo never treats a missing title as unwatched. Only titles Medialore tracks
under a TMDB or TVDB id can be matched by Silo, so others are left out.
"""

from django.db.models import Count, Max
from django.db.models.functions import Coalesce

from app.models import Episode, Movie, Sources, Status
from events.models import ResumePoint

KIND_WATCHED = "watched"
KIND_PROGRESS = "progress"
KINDS = {KIND_WATCHED, KIND_PROGRESS}

DEFAULT_LIMIT = 500
MAX_LIMIT = 1000

ID_SOURCES = (Sources.TMDB.value, Sources.TVDB.value)

# A page token is "<phase>:<last item id>". Watched state lists movies, then
# episodes; each phase is ordered by item id.
PHASE_MOVIE = "movie"
PHASE_EPISODE = "episode"
PHASE_RESUME = "resume"


# Silo drops a watched title without a date, so a play logged without one
# is dated when it was logged.
_LAST_WATCHED = Coalesce(Max("end_date"), Max("created_at"))


class StateRequestError(ValueError):
    """The state request has an unknown kind, page, or limit."""


def parse_limit(raw):
    """Return the page size asked for, or DEFAULT_LIMIT."""
    if raw in (None, ""):
        return DEFAULT_LIMIT
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        msg = "limit must be a whole number"
        raise StateRequestError(msg) from None
    if not 1 <= limit <= MAX_LIMIT:
        msg = f"limit must be between 1 and {MAX_LIMIT}"
        raise StateRequestError(msg)
    return limit


def _parse_page(raw, phases):
    """Return (phase, last item id) for a page token, or the first phase."""
    if raw in (None, ""):
        return phases[0], 0
    phase, _, last_id = raw.partition(":")
    if phase not in phases or not last_id.isdigit():
        msg = "page is not a page token from this server"
        raise StateRequestError(msg)
    return phase, int(last_id)


def list_state(user, kind, page=None, limit=DEFAULT_LIMIT):
    """Return one page of the user's state of the given kind."""
    if kind == KIND_WATCHED:
        phases = (PHASE_MOVIE, PHASE_EPISODE)
        readers = {PHASE_MOVIE: _watched_movies, PHASE_EPISODE: _watched_episodes}
    elif kind == KIND_PROGRESS:
        phases = (PHASE_RESUME,)
        readers = {PHASE_RESUME: _resume_points}
    else:
        msg = "kind must be watched or progress"
        raise StateRequestError(msg)

    phase, after = _parse_page(page, phases)
    items = []
    next_page = None
    for current in phases[phases.index(phase) :]:
        rows, last_id, more = readers[current](user, after, limit - len(items))
        items.extend(rows)
        if more:
            next_page = f"{current}:{last_id}"
            break
        after = 0
        if len(items) >= limit:
            following = phases.index(current) + 1
            if following < len(phases):
                next_page = f"{phases[following]}:0"
            break
    return {"items": items, "next_page": next_page}


def _page(queryset, after, limit):
    """Return (rows, last item id, whether more rows follow)."""
    rows = list(queryset.filter(item_id__gt=after).order_by("item_id")[: limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, (rows[-1]["item_id"] if rows else after), more


def _iso(value):
    return value.isoformat() if value else None


def _media_ids(source, media_id):
    return {source: str(media_id)}


def _watched(row):
    return {"play_count": row["plays"], "last_watched_at": _iso(row["last"])}


def _watched_movies(user, after, limit):
    queryset = (
        Movie.objects.filter(
            user=user,
            status=Status.COMPLETED.value,
            item__source__in=ID_SOURCES,
        )
        .values(
            "item_id",
            "item__media_id",
            "item__source",
            "item__title",
            "item__release_year",
        )
        .annotate(plays=Count("id"), last=_LAST_WATCHED)
    )
    rows, last_id, more = _page(queryset, after, limit)
    items = [
        {
            "key": f"movie:{row['item__source']}:{row['item__media_id']}",
            "type": "movie",
            "title": row["item__title"],
            "year": row["item__release_year"],
            "ids": _media_ids(row["item__source"], row["item__media_id"]),
            "watched": _watched(row),
        }
        for row in rows
    ]
    return items, last_id, more


def _watched_episodes(user, after, limit):
    queryset = (
        Episode.objects.filter(
            related_season__user=user,
            item__source__in=ID_SOURCES,
            item__season_number__isnull=False,
            item__episode_number__isnull=False,
        )
        .values(
            "item_id",
            "item__media_id",
            "item__source",
            "item__title",
            "item__season_number",
            "item__episode_number",
        )
        .annotate(plays=Count("id"), last=_LAST_WATCHED)
    )
    rows, last_id, more = _page(queryset, after, limit)
    items = [
        {
            "key": (
                f"episode:{row['item__source']}:{row['item__media_id']}"
                f":{row['item__season_number']}:{row['item__episode_number']}"
            ),
            "type": "episode",
            "title": row["item__title"],
            "ids": {},
            "series": {
                "ids": _media_ids(row["item__source"], row["item__media_id"]),
            },
            "season": row["item__season_number"],
            "episode": row["item__episode_number"],
            "watched": _watched(row),
        }
        for row in rows
    ]
    return items, last_id, more


def _resume_points(user, after, limit):
    queryset = ResumePoint.objects.filter(user=user).values(
        "id",
        "key",
        "media_type",
        "title",
        "year",
        "ids",
        "series_ids",
        "season",
        "episode",
        "percent",
        "updated_at",
    )
    rows = list(queryset.filter(id__gt=after).order_by("id")[: limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for row in rows:
        item = {
            "key": row["key"],
            "type": row["media_type"],
            "title": row["title"],
            "ids": row["ids"],
            "progress": {
                "percent": row["percent"],
                "paused_at": _iso(row["updated_at"]),
            },
        }
        if row["media_type"] == ResumePoint.MediaType.EPISODE:
            item["series"] = {"ids": row["series_ids"]}
            item["season"] = row["season"]
            item["episode"] = row["episode"]
        else:
            item["year"] = row["year"]
        items.append(item)
    return items, (rows[-1]["id"] if rows else after), more
