"""Parser for Netflix's official weekly top 10 TSV."""

import csv
import logging
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

import requests
from django.conf import settings
from django.db import transaction

from app.models import NetflixTop10Entry
from app.providers import tmdb
from app.providers.services import ProviderAPIError
from users.models import User

logger = logging.getLogger(__name__)

NETFLIX_URL = "https://www.netflix.com/tudum/top10/data/all-weeks-countries.tsv"
RETENTION_WEEKS = 8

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
    return parse_week(lines, countries)[1]


def parse_week(
    lines: Iterable[str], countries: set[str]
) -> tuple[date | None, list[NetflixRow]]:
    """Return the file's newest week and its rows for the given countries.

    The week is None when the file has no data rows.
    """
    reader = csv.reader(lines, delimiter="\t")
    header = next(reader, None)
    if header != EXPECTED_HEADER:
        msg = f"Unexpected Netflix TSV header: {header!r}"
        raise NetflixFormatError(msg)

    rows = [row for row in reader if len(row) == len(EXPECTED_HEADER)]
    if not rows:
        return None, []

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
    return latest, result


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


def countries_in_use() -> set[str]:
    """Return upper-cased regions users have set, excluding UNSET."""
    regions = (
        User.objects.exclude(watch_provider_region="UNSET")
        .values_list("watch_provider_region", flat=True)
        .distinct()
    )
    return {region.upper() for region in regions if region}


def _download(countries: set[str]) -> tuple[date | None, list[NetflixRow]]:
    with requests.get(
        NETFLIX_URL,
        stream=True,
        timeout=settings.REQUEST_TIMEOUT,
    ) as response:
        response.raise_for_status()
        # utf-8-sig drops a BOM that would break the exact header check
        response.encoding = "utf-8-sig"
        return parse_week(response.iter_lines(decode_unicode=True), countries)


def refresh(countries: set[str] | None = None) -> int:
    """Download the latest Netflix top 10 and store it. Return rows written."""
    if countries is None:
        countries = countries_in_use()
    if not countries:
        return 0

    try:
        latest, rows = _download(countries)
    except (requests.RequestException, NetflixFormatError, ValueError):
        logger.exception("Netflix top 10 refresh failed; keeping stored rows")
        return 0
    if not rows:
        logger.info(
            "Netflix top 10 has no rows for %s in week %s",
            ", ".join(sorted(countries)),
            latest,
        )
        return 0

    week = rows[0].week
    stored = set(
        NetflixTop10Entry.objects.filter(week=week).values_list("country", flat=True),
    )
    try:
        matched = [(row, match_title(row)) for row in rows if row.country not in stored]
    except ProviderAPIError:
        # A transient TMDB failure must not store the week as unmatched: the
        # next run retries the whole week.
        logger.exception("Netflix top 10 matching failed for week %s", week)
        return 0

    with transaction.atomic():
        for row, match in matched:
            NetflixTop10Entry.objects.update_or_create(
                week=row.week,
                country=row.country,
                category=row.category,
                rank=row.rank,
                defaults={
                    "show_title": row.show_title,
                    "season_title": row.season_title,
                    "tmdb_id": match[0] if match else None,
                    "media_type": match[1] if match else None,
                },
            )
        # Keep RETENTION_WEEKS weeks in all: the newest and the ones before it.
        cutoff = week - timedelta(weeks=RETENTION_WEEKS - 1)
        NetflixTop10Entry.objects.filter(week__lt=cutoff).delete()
    return len(matched)
