"""Parser for Netflix's official weekly top 10 TSV."""

import csv
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from app.models import NetflixTop10Entry
from app.providers import tmdb

EXPECTED_HEADER = [
    "country_name",
    "country_iso2",
    "week",
    "category",
    "weekly_rank",
    "show_title",
    "season_title",
    "cumulative_weeks_in_top_10",
]

CATEGORY_MAP = {"Films": "film", "TV": "tv"}

TMDB_MEDIA_TYPE = {"film": "movie", "tv": "tv"}
SEASON_SUFFIX = re.compile(
    r":\s*(Season|Part|Volume|Limited Series|Book)\b.*$",
    re.IGNORECASE,
)


class NetflixFormatError(Exception):
    """Raised when the Netflix TSV does not have the expected header."""


@dataclass(frozen=True)
class NetflixRow:
    """One parsed top 10 row."""

    week: date
    country: str
    category: str
    rank: int
    show_title: str
    season_title: str


def parse_latest_week(lines: Iterable[str], countries: set[str]) -> list[NetflixRow]:
    """Return rows of the newest week in the file for the given countries.

    The newest week is taken across all countries, so a country missing from
    that week yields no rows.
    """
    reader = csv.reader(lines, delimiter="\t")
    header = next(reader, None)
    if header != EXPECTED_HEADER:
        msg = f"Unexpected Netflix TSV header: {header!r}"
        raise NetflixFormatError(msg)

    rows = [row for row in reader if len(row) == len(EXPECTED_HEADER)]
    if not rows:
        return []

    latest = max(date.fromisoformat(row[2]) for row in rows)
    latest_iso = latest.isoformat()

    result = []
    for row in rows:
        _, iso2, week, category, rank, title, season, _ = row
        if week != latest_iso or iso2 not in countries:
            continue
        if category not in CATEGORY_MAP:
            continue
        result.append(
            NetflixRow(
                week=latest,
                country=iso2,
                category=CATEGORY_MAP[category],
                rank=int(rank),
                show_title=title,
                season_title="" if season == "N/A" else season,
            ),
        )
    return result


def normalise_title(title: str) -> str:
    """Casefold, strip diacritics and punctuation, collapse whitespace."""
    decomposed = unicodedata.normalize("NFKD", title.casefold())
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    no_punct = "".join(
        " " if unicodedata.category(c).startswith(("P", "S")) else c for c in stripped
    )
    return " ".join(no_punct.split())


def _previous_match(row: NetflixRow, normalised: str) -> tuple[str, str] | None:
    """Return a match stored by an earlier week for the same title."""
    entries = NetflixTop10Entry.objects.filter(
        category=row.category,
        tmdb_id__isnull=False,
    )
    for entry in entries:
        if normalise_title(entry.show_title) == normalised:
            return entry.tmdb_id, entry.media_type or TMDB_MEDIA_TYPE[row.category]
    return None


def _search(media_type: str, query: str) -> tuple[str, str] | None:
    results = tmdb.search(media_type, query, 1)["results"]
    if not results:
        return None
    wanted = normalise_title(query)
    chosen = next(
        (r for r in results if normalise_title(r["title"]) == wanted),
        results[0],
    )
    return str(chosen["media_id"]), media_type


def match_title(row: NetflixRow) -> tuple[str, str] | None:
    """Match a Netflix row to a TMDB (tmdb_id, media_type), or None."""
    previous = _previous_match(row, normalise_title(row.show_title))
    if previous:
        return previous

    media_type = TMDB_MEDIA_TYPE[row.category]
    found = _search(media_type, row.show_title)
    if found or row.category != "tv":
        return found

    stripped = SEASON_SUFFIX.sub("", row.show_title).strip()
    if stripped and stripped != row.show_title:
        return _search(media_type, stripped)
    return None
