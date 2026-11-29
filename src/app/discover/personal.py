"""Personal Discover rows: seeds, "Because you watched" and "Picked for you"."""

import logging
from dataclasses import dataclass

from django.apps import apps
from django.db.models import Max, Q

from app.discover.anime import TrackKey, resolver
from app.models import (
    EPISODE_MEDIA_TYPES,
    TV,
    MediaTypes,
    Movie,
    Sources,
    Status,
)
from app.providers import tmdb
from app.providers.services import ProviderAPIError

logger = logging.getLogger(__name__)

SEED_LIMIT = 5
SEED_MIN_SCORE = 8
ROW_SIZE = 20
MAX_REASONS = 2


@dataclass(frozen=True)
class Seed:
    """A tracked TMDB title the personal rows are built from."""

    media_type: str
    media_id: str
    title: str


def _media_models():
    """Return every Media model a user can own (episodes are not Media)."""
    return [
        apps.get_model("app", media_type)
        for media_type in MediaTypes.values
        if media_type not in EPISODE_MEDIA_TYPES
    ]


def tracked_keys(user) -> dict[TrackKey, str]:
    """Return every key the user tracks, across all sources, mapped to status.

    When a user has several entries for one title, the most recent entry (by
    created_at) gives the status.
    """
    querysets = [
        model.objects.filter(user=user)
        .order_by()
        .values_list(
            "item__source",
            "item__media_type",
            "item__media_id",
            "status",
            "created_at",
        )
        for model in _media_models()
    ]
    rows = querysets[0].union(*querysets[1:], all=True)
    # Oldest first, so the newest entry's status is written last and wins.
    return {
        (source, media_type, media_id): status
        for source, media_type, media_id, status, _ in sorted(
            rows, key=lambda row: row[4]
        )
    }


def _seed_candidates(user):
    """Yield (seed, scored, completed, progressed_at, created_at) per TMDB entry."""
    movies = Movie.objects.filter(
        user=user, item__source=Sources.TMDB.value
    ).values_list(
        "item__media_id",
        "item__title",
        "score",
        "status",
        "progressed_at",
        "created_at",
    )
    for media_id, title, score, status, progressed_at, created_at in movies:
        yield (
            Seed(MediaTypes.MOVIE.value, media_id, title),
            score is not None and score >= SEED_MIN_SCORE,
            status == Status.COMPLETED.value,
            progressed_at,
            created_at,
        )

    # A show's progressed_at is computed from its episodes (see
    # SeriesMixin.progressed_at), so it is aggregated here, skipping specials.
    shows = (
        TV.objects.filter(user=user, item__source=Sources.TMDB.value)
        .annotate(
            best_season_score=Max("seasons__score"),
            last_watched=Max(
                "seasons__episodes__end_date",
                filter=~Q(seasons__item__season_number=0),
            ),
        )
        .values_list(
            "item__media_id",
            "item__title",
            "score",
            "best_season_score",
            "status",
            "last_watched",
            "created_at",
        )
    )
    for media_id, title, score, season_score, status, last, created_at in shows:
        best = max((s for s in (score, season_score) if s is not None), default=None)
        yield (
            Seed(MediaTypes.TV.value, media_id, title),
            best is not None and best >= SEED_MIN_SCORE,
            status == Status.COMPLETED.value,
            last,
            created_at,
        )


def _recency(candidate):
    """Sort key: progressed_at desc (missing last), then created_at desc."""
    _, _, _, progressed_at, created_at = candidate
    return (progressed_at is not None, progressed_at or created_at, created_at)


def seeds(user, limit=SEED_LIMIT) -> list[Seed]:
    """Return up to `limit` TMDB titles the user rated highly or completed."""
    candidates = sorted(_seed_candidates(user), key=_recency, reverse=True)
    scored = [c[0] for c in candidates if c[1]]
    completed = [c[0] for c in candidates if c[2]]

    result: list[Seed] = []
    seen: set[tuple[str, str]] = set()
    for seed in scored + completed:
        key = (seed.media_type, seed.media_id)
        if key in seen:
            continue
        seen.add(key)
        result.append(seed)
        if len(result) == limit:
            break
    return result


def _recommendations(seed: Seed) -> list[dict]:
    """Return TMDB's recommendations for a seed, or [] on a provider error."""
    fetch = tmdb.movie if seed.media_type == MediaTypes.MOVIE.value else tmdb.tv
    try:
        return fetch(seed.media_id)["related"]["recommendations"]
    except ProviderAPIError:
        logger.warning(
            "Recommendations unavailable for %s %s",
            seed.media_type,
            seed.media_id,
            exc_info=True,
        )
        return []


def _untracked(user):
    """Return a predicate telling whether a recommendation is untracked."""
    tracked = tracked_keys(user)
    resolve_key = resolver(user)

    def is_untracked(rec: dict) -> bool:
        media_type, media_id = rec["media_type"], str(rec["media_id"])
        tmdb_key = (Sources.TMDB.value, media_type, media_id)
        key = resolve_key(media_type, media_id)
        return key not in tracked and tmdb_key not in tracked

    return is_untracked


def because_you_watched(user, seed: Seed) -> list[dict]:
    """Return up to 20 untracked recommendations for one seed."""
    recs = _recommendations(seed)
    if not recs:
        return []
    is_untracked = _untracked(user)
    row = [{**rec, "reason": [seed.title]} for rec in recs if is_untracked(rec)]
    return row[:ROW_SIZE]


def picked_for_you(user, seeds: list[Seed]) -> list[dict]:
    """Return the top 20 untracked recommendations across all seeds.

    Candidates rank by how many seeds recommend them, then by their best
    (lowest) position in any seed's list.
    """
    candidates: dict[tuple[str, str], dict] = {}
    for seed in seeds:
        for position, rec in enumerate(_recommendations(seed)):
            key = (rec["media_type"], str(rec["media_id"]))
            entry = candidates.setdefault(
                key,
                {"rec": rec, "seeds": set(), "best": position, "reason": []},
            )
            entry["best"] = min(entry["best"], position)
            seed_key = (seed.media_type, seed.media_id)
            if seed_key not in entry["seeds"]:
                entry["seeds"].add(seed_key)
                entry["reason"].append(seed.title)
    if not candidates:
        return []

    is_untracked = _untracked(user)
    ranked = sorted(
        (e for e in candidates.values() if is_untracked(e["rec"])),
        key=lambda e: (-len(e["seeds"]), e["best"]),
    )
    return [
        {**e["rec"], "reason": e["reason"][:MAX_REASONS]} for e in ranked[:ROW_SIZE]
    ]
