"""Convert a Marquee JSON export into Yamtrack's native CSV import format."""

from app.models import MediaTypes, Sources, Status
from app.providers import services, tmdb
from app.providers.services import ProviderAPIError

CSV_FIELDNAMES = [
    "media_id",
    "source",
    "media_type",
    "season_number",
    "episode_number",
    "title",
    "image",
    "score",
    "progress",
    "status",
    "start_date",
    "end_date",
    "notes",
    "progressed_at",
]


def convert_marquee_export(data):
    """Convert parsed Marquee export JSON into Yamtrack CSV row dicts.

    Returns a tuple of (rows, warnings).
    """
    warnings = []
    rows = []

    rows.extend(_build_movie_rows(data, warnings))

    episode_rows, show_progress = _build_episode_rows(data, warnings)
    tv_rows, season_rows, resolved_season_keys = _build_tv_season_rows(
        data,
        show_progress,
        warnings,
    )
    planning_rows = _build_show_planning_rows(data, show_progress, warnings)

    # Drop episode rows whose parent season/show failed TMDB resolution in
    # _build_tv_season_rows - without a created Season row, bulk import
    # can't resolve Episode.related_season and the whole import aborts.
    episode_rows = [
        row
        for row in episode_rows
        if (row["media_id"], row["season_number"]) in resolved_season_keys
    ]

    # Order is load-bearing: tv, then season, then episode (see Global
    # Constraints in the plan - bulk_create_media resolves related_tv/
    # related_season by looking up already-inserted parent rows).
    rows.extend(tv_rows)
    rows.extend(planning_rows)
    rows.extend(season_rows)
    rows.extend(episode_rows)

    return rows, warnings


def _base_row(media_type, media_id, season_number=None, episode_number=None):
    """Build a CSV row dict with every column defaulted to blank."""
    return {
        "media_id": media_id,
        "source": Sources.TMDB.value,
        "media_type": media_type,
        "season_number": season_number if season_number is not None else "",
        "episode_number": episode_number if episode_number is not None else "",
        "title": "",
        "image": "",
        "score": "",
        "progress": "",
        "status": "",
        "start_date": "",
        "end_date": "",
        "notes": "",
        "progressed_at": "",
    }


def _group_by(records, key):
    """Group a list of dicts by one of their keys, dropping records missing it."""
    grouped = {}
    for record in records:
        value = record.get(key)
        if value is None:
            continue
        grouped.setdefault(value, []).append(record)
    return grouped


def _filter_valid_events(events, record_label, warnings):
    """Drop watch events missing watchedAt, warning once if any were dropped."""
    valid_events = [e for e in events if "watchedAt" in e]
    if len(valid_events) != len(events):
        warnings.append(f"{record_label}: watch event(s) missing watchedAt - skipped")
    return valid_events


def _apply_rating(row, rating, record_label, warnings, *, include_progressed_at):
    """Apply a rating's score/notes/progressed_at onto a row, in place.

    If the rating is missing "score", nothing is applied and a warning is
    appended (a rating without a score is unusable). A rating missing
    "ratedAt" still applies score/notes but leaves progressed_at untouched
    when include_progressed_at is True - that's a minor data-loss-free gap,
    not worth warning about.
    """
    if rating is None:
        return
    if "score" not in rating:
        warnings.append(f"{record_label}: rating missing score - skipped")
        return

    row["score"] = rating["score"]
    if rating.get("review"):
        row["notes"] = rating["review"]
    if include_progressed_at and "ratedAt" in rating:
        row["progressed_at"] = rating["ratedAt"]


def _build_movie_rows(data, warnings):
    """Build one row per movie watch event, or a Planning row per listed/rated movie."""
    movies_by_id = {m["id"]: m for m in data.get("movies", [])}
    movie_history = _group_by(data.get("watchHistory", []), "movieId")
    movie_watchlist_ids = {
        w["movieId"] for w in data.get("watchlist", []) if w.get("movieId")
    }
    movie_ratings = {
        r["movieId"]: r for r in data.get("ratings", []) if r.get("movieId")
    }

    rows = []
    candidate_ids = set(movie_history) | movie_watchlist_ids | set(movie_ratings)

    for movie_id in sorted(candidate_ids):
        movie = movies_by_id.get(movie_id)
        if movie is None:
            warnings.append(
                f"Movie {movie_id}: referenced but not found in export - skipped",
            )
            continue

        if "tmdbId" not in movie:
            warnings.append(f"Movie {movie_id}: missing tmdbId - skipped")
            continue

        tmdb_id = movie["tmdbId"]
        watch_events = movie_history.get(movie_id, [])

        if watch_events:
            valid_events = _filter_valid_events(
                watch_events,
                f"Movie {movie_id}",
                warnings,
            )
            for event in sorted(valid_events, key=lambda e: e["watchedAt"]):
                row = _base_row(MediaTypes.MOVIE.value, tmdb_id)
                row["status"] = Status.COMPLETED.value
                row["end_date"] = event["watchedAt"]
                row["progressed_at"] = event["watchedAt"]
                rows.append(row)
            continue

        row = _base_row(MediaTypes.MOVIE.value, tmdb_id)
        row["status"] = Status.PLANNING.value
        rating = movie_ratings.get(movie_id)
        _apply_rating(
            row,
            rating,
            f"Movie {movie_id}",
            warnings,
            include_progressed_at=True,
        )
        rows.append(row)

    return rows


def _resolve_show_tmdb_id(tvdb_id, show_title, warnings):
    """Resolve a TVDB show id to a TMDB show id, or None with a warning."""
    try:
        response = tmdb.find(str(tvdb_id), "tvdb_id")
    except ProviderAPIError as error:
        warnings.append(
            f"{show_title}: TMDB lookup failed for TVDB ID {tvdb_id}: {error}",
        )
        return None

    tv_results = response.get("tv_results")
    if not tv_results:
        warnings.append(f"{show_title}: no TMDB match for TVDB ID {tvdb_id}")
        return None

    return tv_results[0]["id"]


def _shows_needing_resolution(watched_episode_ids, episodes_by_id, warnings):
    """Collect the set of show ids referenced by watched episodes."""
    show_ids_needed = set()
    for episode_id in watched_episode_ids:
        episode = episodes_by_id.get(episode_id)
        if episode is None:
            continue
        if "showId" not in episode:
            warnings.append(f"Episode {episode_id}: missing showId - skipped")
            continue
        show_ids_needed.add(episode["showId"])
    return show_ids_needed


def _resolve_shows_progress(show_ids_needed, shows_by_id, warnings):
    """Resolve each show id to a TMDB id, returning the initial show_progress map."""
    show_progress = {}
    for show_id in sorted(show_ids_needed):
        show = shows_by_id.get(show_id)
        if show is None:
            warnings.append(
                f"Show {show_id}: referenced by watch history but not in export"
                " - skipped",
            )
            continue
        if "tvdbId" not in show or "title" not in show:
            warnings.append(
                f"Show {show_id}: missing tvdbId or title - skipped",
            )
            continue
        tmdb_id = _resolve_show_tmdb_id(show["tvdbId"], show["title"], warnings)
        if tmdb_id is not None:
            show_progress[show_id] = {"tmdb_id": tmdb_id, "seasons": {}}
    return show_progress


def _build_episode_rows(data, warnings):
    """Build one row per episode watch event.

    Returns (rows, show_progress), where show_progress maps show id to
    {"tmdb_id": int, "seasons": {season_number: {episode_number, ...}}} for
    every show that had at least one watched episode and resolved
    successfully. Tasks 3/4 consume show_progress for TV/Season rollup rows.
    """
    shows_by_id = {s["id"]: s for s in data.get("shows", [])}
    episodes_by_id = {e["id"]: e for e in data.get("episodes", [])}
    episode_history = _group_by(data.get("watchHistory", []), "episodeId")

    rows = []

    watched_episode_ids = set(episode_history)
    show_ids_needed = _shows_needing_resolution(
        watched_episode_ids,
        episodes_by_id,
        warnings,
    )
    show_progress = _resolve_shows_progress(show_ids_needed, shows_by_id, warnings)

    for episode_id in sorted(watched_episode_ids):
        episode = episodes_by_id.get(episode_id)
        if episode is None:
            warnings.append(
                f"Episode {episode_id}: referenced by watch history but not in"
                " export - skipped",
            )
            continue

        if "showId" not in episode:
            continue

        progress = show_progress.get(episode["showId"])
        if progress is None:
            continue

        if "season" not in episode or "episodeNumber" not in episode:
            warnings.append(
                f"Episode {episode_id}: missing season or episodeNumber - skipped",
            )
            continue

        season_number = episode["season"]
        episode_number = episode["episodeNumber"]
        progress["seasons"].setdefault(season_number, set()).add(episode_number)

        valid_events = _filter_valid_events(
            episode_history[episode_id],
            f"Episode {episode_id}",
            warnings,
        )

        for event in sorted(valid_events, key=lambda e: e["watchedAt"]):
            row = _base_row(
                MediaTypes.EPISODE.value,
                progress["tmdb_id"],
                season_number=season_number,
                episode_number=episode_number,
            )
            row["end_date"] = event["watchedAt"]
            row["progressed_at"] = event["watchedAt"]
            rows.append(row)

    return rows, show_progress


def _build_tv_season_rows(data, show_progress, warnings):
    """Build TV and Season rollup rows for every show with watched episodes.

    Returns (tv_rows, season_rows, resolved_season_keys) - callers must keep
    all tv_rows before all season_rows in the final output, and must drop
    any episode row whose (media_id, season_number) isn't in
    resolved_season_keys (an episode row whose parent season/show failed
    TMDB resolution has no parent row to attach to during bulk import).
    """
    tv_rows = []
    season_rows = []
    resolved_season_keys = set()
    shows_by_id = {s["id"]: s for s in data.get("shows", [])}
    ratings_by_show = {
        r["showId"]: r for r in data.get("ratings", []) if r.get("showId")
    }

    for show_id, progress in show_progress.items():
        if not progress["seasons"]:
            continue

        show = shows_by_id[show_id]
        tmdb_id = progress["tmdb_id"]

        try:
            tv_metadata = services.get_media_metadata(
                MediaTypes.TV.value,
                tmdb_id,
                Sources.TMDB.value,
            )
        except ProviderAPIError as error:
            warnings.append(f"{show['title']}: TMDB lookup failed for show: {error}")
            continue

        last_season = tv_metadata.get("last_episode_season")
        show_completed = False
        show_season_rows = []
        show_resolved_seasons = set()

        for season_number, watched_episodes in sorted(progress["seasons"].items()):
            try:
                season_metadata = services.get_media_metadata(
                    MediaTypes.SEASON.value,
                    tmdb_id,
                    Sources.TMDB.value,
                    season_numbers=[season_number],
                )
            except ProviderAPIError as error:
                warnings.append(
                    f"{show['title']} S{season_number}: TMDB lookup failed: {error}",
                )
                continue

            max_progress = season_metadata["max_progress"]
            season_row = _base_row(
                MediaTypes.SEASON.value,
                tmdb_id,
                season_number=season_number,
            )
            if len(watched_episodes) >= max_progress:
                season_row["status"] = Status.COMPLETED.value
                if last_season == season_number:
                    show_completed = True
            else:
                season_row["status"] = Status.IN_PROGRESS.value
            show_season_rows.append(season_row)
            show_resolved_seasons.add((tmdb_id, season_number))

        tv_row = _base_row(MediaTypes.TV.value, tmdb_id)
        tv_row["status"] = (
            Status.COMPLETED.value if show_completed else Status.IN_PROGRESS.value
        )
        rating = ratings_by_show.get(show_id)
        _apply_rating(
            tv_row,
            rating,
            show["title"],
            warnings,
            include_progressed_at=False,
        )

        tv_rows.append(tv_row)
        season_rows.extend(show_season_rows)
        resolved_season_keys.update(show_resolved_seasons)

    return tv_rows, season_rows, resolved_season_keys


def _build_show_planning_rows(data, show_progress, warnings):
    """Build a Planning-status TV row for shows with no watched episodes."""
    shows_by_id = {s["id"]: s for s in data.get("shows", [])}
    watchlist_show_ids = {
        w["showId"] for w in data.get("watchlist", []) if w.get("showId")
    }
    ratings_by_show = {
        r["showId"]: r for r in data.get("ratings", []) if r.get("showId")
    }

    candidate_ids = (watchlist_show_ids | set(ratings_by_show)) - set(show_progress)
    rows = []

    for show_id in sorted(candidate_ids):
        show = shows_by_id.get(show_id)
        if show is None:
            warnings.append(
                f"Show {show_id}: referenced but not found in export - skipped",
            )
            continue

        if "tvdbId" not in show or "title" not in show:
            warnings.append(
                f"Show {show_id}: missing tvdbId or title - skipped",
            )
            continue

        tmdb_id = _resolve_show_tmdb_id(show["tvdbId"], show["title"], warnings)
        if tmdb_id is None:
            continue

        row = _base_row(MediaTypes.TV.value, tmdb_id)
        row["status"] = Status.PLANNING.value
        rating = ratings_by_show.get(show_id)
        _apply_rating(
            row,
            rating,
            f"Show {show_id}",
            warnings,
            include_progressed_at=True,
        )
        rows.append(row)

    return rows
