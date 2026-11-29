from dataclasses import dataclass

from django.core.cache import cache

from app.providers import services

CACHE_KEY = "anibridge_v3_mapping_data"
URL = (
    "https://github.com/anibridge/anibridge-mappings/releases/download/v3/"
    "mappings.min.json"
)


def fetch_mapping_data():
    """Fetch anime mapping data with caching."""
    data = cache.get(CACHE_KEY)
    if data is None:
        data = services.api_request(
            "GITHUB",
            "GET",
            URL,
        )
        cache.set(CACHE_KEY, data)
    return data


def get_mal_id_from_anidb(mapping_data, anidb_id, episode_number):
    """Find a MAL ID from AniBridge's AniDB-based anime mappings."""
    descriptors = [f"anidb:{anidb_id}:R"]
    descriptors.extend(
        descriptor
        for descriptor in mapping_data
        if descriptor.startswith(f"anidb:{anidb_id}:") and descriptor not in descriptors
    )

    for descriptor in descriptors:
        mal_id, mal_episode_number = _get_mal_mapping(
            mapping_data,
            descriptor,
            episode_number,
        )
        if mal_id:
            return mal_id, mal_episode_number
    return None, None


def get_mal_id_from_tvdb(
    mapping_data,
    tvdb_id,
    season_number,
    episode_number,
):
    """Find a MAL ID from AniBridge's TVDB-based anime mappings."""
    return _get_mal_mapping(
        mapping_data,
        f"tvdb_show:{tvdb_id}:s{season_number}",
        episode_number,
    )


def cached_mal_id_from_tvdb(tvdb_id, season_number):
    """Return the MAL ID of a TVDB season, or None, caching each lookup.

    The full mapping is several MB, so loading it for every anime card made
    anime-heavy pages slow. Each season's answer is cached on its own (a
    miss too), so the mapping only loads the first time a season is seen.
    """
    cache_key = f"{CACHE_KEY}_tvdb_mal_{tvdb_id}_s{season_number}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached["mal_id"]

    mal_id, _ = get_mal_id_from_tvdb(
        fetch_mapping_data(),
        tvdb_id,
        season_number,
        None,
    )
    cache.set(cache_key, {"mal_id": mal_id})
    return mal_id


def is_tvdb_anime_season(mapping_data, tvdb_id, season_number):
    """Return whether AniBridge tracks this TVDB series+season as anime at all.

    Existence-only check, deliberately ignoring episode ranges - callers that
    already have a native TVDB episode number don't need range translation,
    and range-parsing edge cases (e.g. an episode number outside every range
    a target understands) must never cause a real anime episode to be
    misclassified as non-anime.
    """
    return f"tvdb_show:{tvdb_id}:s{season_number}" in mapping_data


def get_tvdb_episode_from_tmdb(mapping_data, tmdb_id, season_number, episode_number):
    """Map a TMDB show episode onto the TVDB anime season AniBridge pairs it with.

    TMDB often splits an anime sequel into its own show (Cyberpunk:
    Edgerunners 2 is TMDB 326788 season 1) where TVDB keeps it as a later
    season of the original series (TVDB 384541 season 2). Returns
    (tvdb_id, season_number, episode_number), or None when AniBridge has no
    TVDB target for this TMDB season or the episode falls outside its ranges.
    """
    targets = mapping_data.get(f"tmdb_show:{tmdb_id}:s{season_number}", {})
    for target_descriptor, ranges in targets.items():
        provider, tvdb_id, *rest = target_descriptor.split(":")
        if provider != "tvdb_show" or not rest:
            continue

        tvdb_episode_number = _map_episode_number(ranges, episode_number)
        if tvdb_episode_number is not None:
            return int(tvdb_id), int(rest[0][1:]), tvdb_episode_number

    return None


def get_tvdb_id_from_tmdb_show(mapping_data, tmdb_id):
    """Return the TVDB series AniBridge maps any non-special TMDB season onto."""
    prefix = f"tmdb_show:{tmdb_id}:s"
    for source_descriptor, targets in mapping_data.items():
        if not source_descriptor.startswith(prefix):
            continue
        if source_descriptor == f"{prefix}0":
            continue

        for target_descriptor in targets:
            provider, tvdb_id, *_ = target_descriptor.split(":")
            if provider == "tvdb_show":
                return int(tvdb_id)

    return None


def get_mal_id_from_tmdb_movie(mapping_data, tmdb_movie_id):
    """Find MAL ID from TMDB movie mapping."""
    return _get_mal_mapping(
        mapping_data,
        f"tmdb_movie:{tmdb_movie_id}",
    )


def get_mal_id_from_imdb(mapping_data, imdb_id):
    """Find MAL ID from IMDB ID mapping."""
    return _get_mal_mapping(
        mapping_data,
        f"imdb_movie:{imdb_id}",
    )


def get_tvdb_candidates_for_mal_id(mapping_data, mal_id):
    """Return every TVDB season that maps to the given MAL id.

    Each candidate is (tvdb_id, season_number, ranges) - ranges is that specific
    target's own episode-range dict, since one TVDB season can map to multiple
    distinct MAL ids for different story-arc episode sub-ranges.
    """
    target_descriptor = f"mal:{mal_id}"
    candidates = []

    for source_descriptor, targets in mapping_data.items():
        if not source_descriptor.startswith("tvdb_show:"):
            continue
        if target_descriptor not in targets:
            continue

        _, tvdb_id, season_part = source_descriptor.split(":")
        season_number = int(season_part[1:])
        candidates.append((int(tvdb_id), season_number, targets[target_descriptor]))

    return candidates


def map_mal_progress_to_tvdb(ranges, mal_progress):
    """Return the TVDB season-relative episode number for a flat MAL progress count.

    Best-effort: only handles simple, single-segment target ranges (no ratio
    compression, no comma-separated multi-segment target lists). Returns None
    if mal_progress doesn't fall in any range this function understands -
    callers should treat None as "can't determine", not "definitely out of
    range".
    """
    if not ranges:
        return mal_progress

    for source_range, target_range in ranges.items():
        if "|" in target_range or "," in target_range:
            continue

        target_start, target_end = _parse_episode_range(target_range)
        if mal_progress < target_start:
            continue
        if target_end is not None and mal_progress > target_end:
            continue

        source_start, _ = _parse_episode_range(source_range)
        return source_start + (mal_progress - target_start)

    return None


NOT_FOUND = "not_found"
NO_CLEAN_CANDIDATE = "no_clean_candidate"
MULTIPLE_CLEAN_CANDIDATES = "multiple_clean_candidates"
SINGLE_CLEAN_CANDIDATE = "single_clean_candidate"


@dataclass
class MappingClassification:
    """Result of classifying a flat MAL id + progress count against AniBridge data."""

    outcome: str
    tvdb_id: int | None = None
    season_number: int | None = None
    episode_number: int | None = None


def classify_mal_mapping(mapping_data, mal_id, progress):
    """Classify how a flat MAL id + progress count maps onto a TVDB season.

    NOT_FOUND/NO_CLEAN_CANDIDATE/MULTIPLE_CLEAN_CANDIDATES carry no location data
    - callers must not write anything for those outcomes. SINGLE_CLEAN_CANDIDATE
    carries the one TVDB season + season-relative episode number this row
    resolves to.

    progress == 0 (never started) skips the range check entirely: it's
    SINGLE_CLEAN_CANDIDATE with episode_number=0 whenever exactly one TVDB
    candidate exists, regardless of that candidate's range shape, since
    map_mal_progress_to_tvdb only returns 0 cleanly for simple/empty ranges.
    """
    candidates = get_tvdb_candidates_for_mal_id(mapping_data, mal_id)
    if not candidates:
        return MappingClassification(NOT_FOUND)

    if progress == 0:
        if len(candidates) > 1:
            return MappingClassification(MULTIPLE_CLEAN_CANDIDATES)
        tvdb_id, season_number, _ranges = candidates[0]
        return MappingClassification(SINGLE_CLEAN_CANDIDATE, tvdb_id, season_number, 0)

    matches = []
    for tvdb_id, season_number, ranges in candidates:
        episode_number = map_mal_progress_to_tvdb(ranges, progress)
        if episode_number is not None:
            matches.append((tvdb_id, season_number, episode_number))

    if not matches:
        return MappingClassification(NO_CLEAN_CANDIDATE)
    if len(matches) > 1:
        return MappingClassification(MULTIPLE_CLEAN_CANDIDATES)

    tvdb_id, season_number, episode_number = matches[0]
    return MappingClassification(
        SINGLE_CLEAN_CANDIDATE,
        tvdb_id,
        season_number,
        episode_number,
    )


def _get_mal_mapping(mapping_data, source_descriptor, episode_number=None):
    """Return a MAL ID and optional episode number for an AniBridge descriptor."""
    targets = mapping_data.get(source_descriptor, {})
    for target_descriptor, ranges in targets.items():
        mal_id = _parse_mal_descriptor(target_descriptor)
        if mal_id is None:
            continue

        if episode_number is None:
            return mal_id, None

        mapped_episode_number = _map_episode_number(ranges, episode_number)
        if mapped_episode_number is not None:
            return mal_id, mapped_episode_number

    return None, None


def _parse_mal_descriptor(descriptor):
    """Parse MAL ID from an AniBridge target descriptor."""
    provider, media_id, *_ = descriptor.split(":")
    if provider != "mal":
        return None
    return _parse_mal_id(media_id)


def _map_episode_number(ranges, episode_number):
    """Map a source episode number through AniBridge episode ranges."""
    if not ranges:
        return episode_number

    for source_range, target_range in ranges.items():
        source_start, source_end = _parse_episode_range(source_range)
        if episode_number < source_start:
            continue
        if source_end is not None and episode_number > source_end:
            continue

        source_offset = episode_number - source_start
        return _map_target_episode_number(target_range, source_offset)

    return None


def _map_target_episode_number(target_range, source_offset):
    """Return the target episode at a zero-based source range offset."""
    target_ranges, _, ratio_text = target_range.partition("|")
    target_start, _ = _parse_episode_range(target_ranges.split(",")[0])

    if ratio_text:
        ratio = int(ratio_text)
        if ratio > 0:
            return target_start + ((source_offset + 1) * ratio) - 1
        return target_start + ((source_offset + 1) // abs(ratio))

    remaining_offset = source_offset
    for target_range_part in target_ranges.split(","):
        target_start, target_end = _parse_episode_range(target_range_part)
        if target_end is None:
            return target_start + remaining_offset

        target_length = target_end - target_start + 1
        if remaining_offset < target_length:
            return target_start + remaining_offset
        remaining_offset -= target_length

    return None


def _parse_episode_range(episode_range):
    """Parse an AniBridge episode range into start and optional end numbers."""
    if "-" not in episode_range:
        episode_number = int(episode_range)
        return episode_number, episode_number

    start, end = episode_range.split("-", 1)
    return int(start), int(end) if end else None


def _parse_mal_id(mal_id):
    """Parse MAL ID from potentially comma-separated string."""
    if isinstance(mal_id, str) and "," in mal_id:
        mal_id = mal_id.split(",")[0].strip()
    if isinstance(mal_id, str) and mal_id.isdigit():
        return int(mal_id)
    return mal_id
