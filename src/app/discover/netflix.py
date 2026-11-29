"""Parser for Netflix's official weekly top 10 TSV."""

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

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
