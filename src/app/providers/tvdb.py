import contextvars
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers
from app.models import MediaTypes, Sources
from app.providers import services, tmdb

logger = logging.getLogger(__name__)

PROVIDER = "TVDB"
BASE_URL = "https://api4.thetvdb.com/v4"
ACCESS_TOKEN_CACHE_KEY = "tvdb_access_token"  # noqa: S105
ACCESS_TOKEN_TIMEOUT = 60 * 60 * 24 * 29  # tokens are valid for 1 month
TMDB_REMOTE_ID_TYPE = 12
TMDB_REMOTE_ID_SOURCE_NAME = "TheMovieDB.com"
BACKGROUND_ARTWORK_TYPE = 3  # TVDB artwork type id of a series background
DEFAULT_TRANSLATION_LANG = "eng"
# A season build fetches one translation per episode; doing them one after
# another made a cold 26-episode season take ~11 s, so they run in parallel.
TRANSLATION_FETCH_WORKERS = 8
# Several gunicorn workers often build the same season at once (Home loads
# one deferred episode label per card). A short cache lock lets one of them
# fetch a missing translation while the others wait for the cached result.
# The wait is bounded, so a lock left by a dead worker only delays the
# others; the lock itself expires on its own.
TRANSLATION_LOCK_TIMEOUT = 60  # seconds
TRANSLATION_LOCK_WAIT = 10  # seconds
TRANSLATION_LOCK_POLL_INTERVAL = 0.05  # seconds
# TVDB country codes (ISO 3166-1 alpha-3) mapped to the timezone of the
# country's main broadcast region, used to place a series' local airsTime.
COUNTRY_TIMEZONES = {
    "arg": "America/Argentina/Buenos_Aires",
    "aus": "Australia/Sydney",
    "aut": "Europe/Vienna",
    "bel": "Europe/Brussels",
    "bra": "America/Sao_Paulo",
    "can": "America/Toronto",
    "che": "Europe/Zurich",
    "chn": "Asia/Shanghai",
    "deu": "Europe/Berlin",
    "dnk": "Europe/Copenhagen",
    "esp": "Europe/Madrid",
    "fin": "Europe/Helsinki",
    "fra": "Europe/Paris",
    "gbr": "Europe/London",
    "ind": "Asia/Kolkata",
    "irl": "Europe/Dublin",
    "ita": "Europe/Rome",
    "jpn": "Asia/Tokyo",
    "kor": "Asia/Seoul",
    "mex": "America/Mexico_City",
    "nld": "Europe/Amsterdam",
    "nor": "Europe/Oslo",
    "nzl": "Pacific/Auckland",
    "pol": "Europe/Warsaw",
    "swe": "Europe/Stockholm",
    "tur": "Europe/Istanbul",
    "twn": "Asia/Taipei",
    "usa": "America/New_York",
    "zaf": "Africa/Johannesburg",
}
# TVDB's translation endpoints take 3-letter ISO 639-2 codes, but TMDB_LANG
# is configured as a 2-letter ISO 639-1 code (TMDB's own convention) - e.g.
# TMDB_LANG="de" sent as-is 404s against TVDB (no such 2-letter language
# code there), silently falling through to the English default every time
# regardless of TMDB_LANG. ISO 639-2 has two forms for several languages
# (bibliographic "ger"/terminology "deu" for German, etc.) and TVDB's own
# docs don't say which one it expects, so every known candidate is tried,
# not just one guess - only the common cases are mapped; anything unmapped
# is passed through as-is (same as before this map existed).
ISO_639_1_TO_TVDB_LANG_CANDIDATES = {
    "en": ("eng",),
    "de": ("deu", "ger"),
    "fr": ("fra", "fre"),
    "es": ("spa",),
    "it": ("ita",),
    "pt": ("por",),
    "nl": ("nld", "dut"),
    "ru": ("rus",),
    "ja": ("jpn",),
    "ko": ("kor",),
    "zh": ("zho", "chi"),
    "ar": ("ara",),
    "tr": ("tur",),
    "pl": ("pol",),
    "sv": ("swe",),
    "da": ("dan",),
    "fi": ("fin",),
    "no": ("nor",),
    "cs": ("ces", "cze"),
    "el": ("ell", "gre"),
    "hu": ("hun",),
    "he": ("heb",),
    "hi": ("hin",),
    "th": ("tha",),
    "vi": ("vie",),
    "uk": ("ukr",),
    "ro": ("ron", "rum"),
}


def to_tvdb_lang_candidates(iso_639_1_code):
    """Return the TVDB 3-letter code(s) to try for a 2-letter TMDB_LANG code.

    A tuple, since ISO 639-2 has two forms (bibliographic/terminology) for
    several languages and it isn't documented which one TVDB expects.
    Falls back to the input unchanged when unmapped (e.g. already 3-letter).
    """
    return ISO_639_1_TO_TVDB_LANG_CANDIDATES.get(iso_639_1_code, (iso_639_1_code,))


def handle_error(error):
    """Handle TVDB API errors."""
    error_resp = error.response
    status_code = error_resp.status_code

    if status_code == requests.codes.unauthorized:
        logger.warning("TVDB access token is invalid or expired, refreshing")
        cache.delete(ACCESS_TOKEN_CACHE_KEY)
        return {"retry": True}

    raise services.ProviderAPIError(PROVIDER, error)


def get_access_token():
    """Return a cached TVDB access token."""
    if not settings.TVDB_API:
        logger.debug("Skipping TVDB lookup because TVDB_API is not configured")
        return None

    access_token = cache.get(ACCESS_TOKEN_CACHE_KEY)
    if access_token is None:
        payload = {"apikey": settings.TVDB_API}

        try:
            response = services.api_request(
                PROVIDER,
                "POST",
                f"{BASE_URL}/login",
                params=payload,
            )
        except requests.exceptions.HTTPError as error:
            handle_error(error)

        access_token = response.get("data", {}).get("token")
        if not access_token:
            return None

        cache.set(
            ACCESS_TOKEN_CACHE_KEY,
            access_token,
            ACCESS_TOKEN_TIMEOUT,
        )

    return access_token


def _fetch_translation(resource, resource_id, lang):
    """Return the raw translation data for one TVDB resource/language, or None if missing."""  # noqa: E501, W505
    access_token = get_access_token()
    if not access_token:
        return None

    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{BASE_URL}/{resource}/{resource_id}/translations/{lang}"

    try:
        response = services.api_request(PROVIDER, "GET", url, headers=headers)
    except requests.exceptions.HTTPError as error:
        if error.response.status_code == requests.codes.not_found:
            logger.info("TVDB translation not found: %s", url)
            return None
        logger.warning(
            "TVDB translation request failed (%s): %s",
            error.response.status_code,
            url,
        )
        error_resp = handle_error(error)
        if not (error_resp and error_resp.get("retry")):
            return None
        headers["Authorization"] = f"Bearer {get_access_token()}"
        try:
            response = services.api_request(PROVIDER, "GET", url, headers=headers)
        except requests.exceptions.HTTPError as retry_error:
            if retry_error.response.status_code == requests.codes.not_found:
                logger.info("TVDB translation not found on retry: %s", url)
                return None
            raise

    logger.info("TVDB translation found: %s -> %r", url, response.get("data"))
    return response.get("data")


def get_translation(resource, resource_id, lang):
    """Return {"name", "overview"} for a TVDB resource, falling back to English.

    lang is TMDB_LANG's 2-letter ISO 639-1 code (or already a 3-letter one) -
    expanded to every TVDB 3-letter candidate worth trying, since TVDB uses
    3-letter codes and ISO 639-2 has two forms for several languages.
    """
    cache_key = translation_cache_key(resource, resource_id, lang)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    lock_key = f"{cache_key}_lock"
    # A cache-only page never waits for another worker's fetch: the fetch
    # below raises MetadataNotCachedError straight away instead.
    have_lock = False
    if not services.is_cache_only():
        have_lock, cached = _wait_for_translation_lock(cache_key, lock_key)
        if cached is not None:
            return cached

    try:
        candidates = [*to_tvdb_lang_candidates(lang), DEFAULT_TRANSLATION_LANG]
        data = None
        for candidate_lang in dict.fromkeys(candidates):
            data = _fetch_translation(resource, resource_id, candidate_lang)
            if data:
                break

        # Misses are cached too, so a missing translation isn't re-requested.
        result = {
            "name": data.get("name") if data else None,
            "overview": data.get("overview") if data else None,
        }
        cache.set(cache_key, result)
        return result
    finally:
        if have_lock:
            cache.delete(lock_key)


def _wait_for_translation_lock(cache_key, lock_key):
    """Take the fetch lock of a translation, or wait for whoever holds it.

    Returns (have_lock, cached): cached is the translation when another
    worker cached it meanwhile. After TRANSLATION_LOCK_WAIT without either,
    gives up (have_lock False) so the caller fetches it itself.
    """
    deadline = time.monotonic() + TRANSLATION_LOCK_WAIT
    while not cache.add(lock_key, 1, TRANSLATION_LOCK_TIMEOUT):
        if time.monotonic() >= deadline:
            logger.debug("TVDB translation lock wait timed out: %s", cache_key)
            return False, None
        time.sleep(TRANSLATION_LOCK_POLL_INTERVAL)
        cached = cache.get(cache_key)
        if cached is not None:
            return False, cached
    # The previous lock holder may have cached it just before releasing.
    cached = cache.get(cache_key)
    if cached is not None:
        cache.delete(lock_key)
        return False, cached
    return True, None


def translation_cache_key(resource, resource_id, lang):
    """Return the cache key of get_translation() for a TVDB resource."""
    return f"tvdb_translation_{resource}_{resource_id}_{lang}"


def get_translations(resource, resource_ids, lang):
    """Return {resource_id: get_translation(...)} for many resources at once.

    Cached translations are read in one round trip; the missing ones are
    fetched in parallel. Each thread runs in a copy of the caller's context,
    so services.cache_only() still applies there.
    """
    cache_keys = {
        resource_id: translation_cache_key(resource, resource_id, lang)
        for resource_id in resource_ids
    }
    cached = cache.get_many(list(cache_keys.values()))
    translations = {
        resource_id: cached[cache_key]
        for resource_id, cache_key in cache_keys.items()
        if cache_key in cached
    }
    missing = [
        resource_id for resource_id in cache_keys if resource_id not in translations
    ]
    if not missing:
        return translations

    workers = min(len(missing), TRANSLATION_FETCH_WORKERS)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            resource_id: executor.submit(
                contextvars.copy_context().run,
                get_translation,
                resource,
                resource_id,
                lang,
            )
            for resource_id in missing
        }
    translations.update(
        {resource_id: future.result() for resource_id, future in futures.items()},
    )
    return translations


def episode_by_id(episode_id):
    """Return TVDB base metadata for a single episode ID."""
    cache_key = f"tvdb_episode_{episode_id}"
    cached_episode = cache.get(cache_key)
    if cached_episode is not None:
        return cached_episode

    access_token = get_access_token()
    if not access_token:
        return None

    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{BASE_URL}/episodes/{episode_id}"

    try:
        response = services.api_request(
            PROVIDER,
            "GET",
            url,
            headers=headers,
        )
    except requests.exceptions.HTTPError as error:
        error_resp = handle_error(error)
        if error_resp and error_resp.get("retry"):
            headers["Authorization"] = f"Bearer {get_access_token()}"
            response = services.api_request(
                PROVIDER,
                "GET",
                url,
                headers=headers,
            )
        else:
            return None

    episode_data = response.get("data", {})
    data = {
        "episode_id": episode_data.get("id"),
        "series_id": episode_data.get("seriesId"),
        "season_number": episode_data.get("seasonNumber"),
        "episode_number": episode_data.get("number"),
    }

    if not all(
        data[key] is not None
        for key in ("series_id", "season_number", "episode_number")
    ):
        logger.debug("TVDB episode metadata incomplete for episode ID %s", episode_id)
        return None

    cache.set(cache_key, data)
    return data


def _series_extended(series_id):
    """Return the TVDB series extended record, or None when unavailable."""
    access_token = get_access_token()
    if not access_token:
        return None

    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{BASE_URL}/series/{series_id}/extended"

    try:
        response = services.api_request(
            PROVIDER,
            "GET",
            url,
            headers=headers,
        )
    except requests.exceptions.HTTPError as error:
        error_resp = handle_error(error)
        if error_resp and error_resp.get("retry"):
            headers["Authorization"] = f"Bearer {get_access_token()}"
            response = services.api_request(
                PROVIDER,
                "GET",
                url,
                headers=headers,
            )
        else:
            return None

    return response.get("data", {})


def series_tmdb_id(series_id):
    """Return the TMDB series ID from a TVDB series extended record."""
    cache_key = f"tvdb_series_tmdb_id_{series_id}"
    cached_tmdb_id = cache.get(cache_key)
    if cached_tmdb_id is not None:
        return cached_tmdb_id

    series_data = _series_extended(series_id)
    if series_data is None:
        return None

    remote_ids = series_data.get("remoteIds") or []
    tmdb_id = next(
        (
            remote_id.get("id")
            for remote_id in remote_ids
            if (
                remote_id.get("type") == TMDB_REMOTE_ID_TYPE
                or remote_id.get("sourceName") == TMDB_REMOTE_ID_SOURCE_NAME
            )
        ),
        None,
    )

    if not tmdb_id:
        logger.debug("TVDB series metadata has no TMDB ID for series ID %s", series_id)
        return None

    cache.set(cache_key, tmdb_id)
    return tmdb_id


def series_air_time(series_id):
    """Return the series' local air time and its timezone, or None.

    TVDB stores air times on the series as a local "HH:MM" string. The timezone
    is not given, so it is derived from the original country, the same way
    Sonarr does it.
    """
    cache_key = f"tvdb_series_air_time_{series_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None

    series_data = _series_extended(series_id)
    if series_data is None:
        return None

    air_time = None
    airs_time = series_data.get("airsTime")
    country = (
        series_data.get("originalCountry")
        or (series_data.get("originalNetwork") or {}).get("country")
        or ""
    ).lower()
    timezone_name = COUNTRY_TIMEZONES.get(country)
    if airs_time and timezone_name:
        try:
            parsed = datetime.strptime(airs_time, "%H:%M").time()  # noqa: DTZ007
        except ValueError:
            logger.debug(
                "TVDB series %s has an unparseable airsTime: %s",
                series_id,
                airs_time,
            )
        else:
            air_time = {"time": parsed, "timezone": timezone_name}

    # Cache misses as {} so shows without an air time are not refetched.
    cache.set(cache_key, air_time or {})
    return air_time


def get_search_result_title(result, lang):
    """Return the best-matching title from a TVDB search result.

    lang is TMDB_LANG's 2-letter code - expanded to every TVDB 3-letter
    candidate worth trying, same reasoning as get_translation().
    """
    translations = result.get("translations") or {}
    for candidate_lang in dict.fromkeys(
        [*to_tvdb_lang_candidates(lang), DEFAULT_TRANSLATION_LANG],
    ):
        if translations.get(candidate_lang):
            return translations[candidate_lang]
    return result.get("name")


def search(query, page):
    """Search for anime series on TheTVDB."""
    cache_key = f"search_{Sources.TVDB.value}_{query}_{page}"
    data = cache.get(cache_key)

    if data is None:
        access_token = get_access_token()
        if not access_token:
            return helpers.format_search_response(page, 1, 0, [])

        headers = {"Authorization": f"Bearer {access_token}"}
        params = {"query": query, "type": "series", "page": page - 1}
        url = f"{BASE_URL}/search"

        try:
            response = services.api_request(
                PROVIDER, "GET", url, params=params, headers=headers
            )
        except requests.exceptions.HTTPError as error:
            error_resp = handle_error(error)
            if error_resp and error_resp.get("retry"):
                headers["Authorization"] = f"Bearer {get_access_token()}"
                response = services.api_request(
                    PROVIDER, "GET", url, params=params, headers=headers
                )
            else:
                return helpers.format_search_response(page, 1, 0, [])

        results = response.get("data") or []
        lang = settings.TMDB_LANG
        formatted = [
            {
                "media_id": result["tvdb_id"],
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SERIES.value,
                "title": get_search_result_title(result, lang),
                "image": result.get("image_url") or settings.IMG_NONE,
            }
            for result in results
        ]

        links = response.get("links") or {}
        data = helpers.format_search_response(
            page,
            links.get("page_size") or 50,
            links.get("total_items") or len(formatted),
            formatted,
        )
        cache.set(cache_key, data)

    return data


def get_backdrop(artworks):
    """Return the highest-scored series background (artwork type 3), or ""."""
    backgrounds = [
        artwork
        for artwork in artworks or []
        if artwork.get("type") == BACKGROUND_ARTWORK_TYPE
    ]
    if not backgrounds:
        return ""
    best = max(backgrounds, key=lambda artwork: artwork.get("score") or 0)
    return best.get("image") or ""


def get_genres(genres):
    """Return the genre names for the media."""
    if genres:
        return [genre["name"] for genre in genres]
    return None


def get_studios(companies):
    """Return the studio names for the media."""
    if not companies:
        return None
    studios = [
        company["name"]
        for company in companies
        if company.get("companyType", {}).get("companyTypeName") == "Studio"
    ]
    return studios or None


def get_country(country_code):
    """Return the original production country code for the media, if known."""
    if country_code:
        return country_code.upper()
    return None


def get_languages(language_code):
    """Return the original language for the media, if known."""
    if language_code:
        return [language_code.upper()]
    return None


def get_runtime(episodes):
    """Return the typical episode runtime for the media, if known."""
    runtime_minutes = next(
        (episode.get("runtime") for episode in episodes if episode.get("runtime")),
        None,
    )
    if runtime_minutes:
        return tmdb.get_readable_duration(runtime_minutes)
    return None


def get_external_links(remote_ids):
    """Build an external links dictionary from a TVDB remote IDs list."""
    links = {}
    for remote_id in remote_ids or []:
        remote_id_value = remote_id.get("id")
        if not remote_id_value:
            continue
        if remote_id.get("sourceName") == "IMDB":
            links["IMDb"] = f"https://www.imdb.com/title/{remote_id_value}/"
        elif remote_id.get("sourceName") == "TheMovieDB.com":
            links["TMDB"] = f"https://www.themoviedb.org/tv/{remote_id_value}"
    return links


def get_official_seasons(seasons):
    """Return season summaries for the 'official' TVDB season ordering only."""
    return [
        season for season in seasons if season.get("type", {}).get("type") == "official"
    ]


def get_series_episodes(media_id):
    """Return every official-order episode for a series, across all pages, cached."""
    cache_key = series_episodes_cache_key(media_id)
    episodes = cache.get(cache_key)
    if episodes is not None:
        return episodes

    access_token = get_access_token()
    if not access_token:
        return []

    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{BASE_URL}/series/{media_id}/episodes/official"
    params = {"page": 0}
    episodes = []

    while url:
        try:
            response = services.api_request(
                PROVIDER, "GET", url, params=params, headers=headers
            )
        except requests.exceptions.HTTPError as error:
            error_resp = handle_error(error)
            if not (error_resp and error_resp.get("retry")):
                return []
            headers["Authorization"] = f"Bearer {get_access_token()}"
            response = services.api_request(
                PROVIDER, "GET", url, params=params, headers=headers
            )

        episodes.extend(response.get("data", {}).get("episodes", []))
        url = response.get("links", {}).get("next")
        params = None  # the "next" link already includes the page/query string

    cache.set(cache_key, episodes)
    return episodes


def get_released_episode_count(media_id, season_number, current_date):
    """Count a season's already-aired episodes, without fetching translations.

    Reuses the cached raw episode list (one API call per series, refreshed
    only on cache miss) instead of series_with_seasons(), which fetches a
    translation per episode - too expensive to run per-request on every
    anime season shown on the home page.
    """
    episodes = get_series_episodes(media_id)
    return sum(
        1
        for episode in episodes
        if episode["seasonNumber"] == season_number
        and helpers.is_released_date(episode.get("aired"), current_date)
    )


def get_season_title(season_number):
    """Return a synthesized season title (TVDB rarely has clean anime season names)."""
    if season_number == 0:
        return "Specials"
    return f"Season {season_number}"


def get_season_first_air_date(episodes, season_number):
    """Return the earliest aired date among a season's episodes, if any."""
    air_dates = sorted(
        episode["aired"]
        for episode in episodes
        if episode["seasonNumber"] == season_number and episode.get("aired")
    )
    return air_dates[0] if air_dates else None


def process_series(response, media_id):
    """Shape a TVDB series/extended response into Medialore's anime metadata.

    Shapes the response into Medialore's anime metadata contract.
    """
    translation = get_translation("series", media_id, settings.TMDB_LANG)
    title = translation["name"] or response["name"]
    episodes = get_series_episodes(media_id)
    series_image = response.get("image") or settings.IMG_NONE

    related_seasons = sorted(
        (
            {
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SEASON.value,
                "media_id": media_id,
                "title": title,
                "season_title": get_season_title(season["number"]),
                "season_number": season["number"],
                # TVDB often has no per-season artwork for anime; fall back
                # to the series poster like Jellyfin does.
                "image": season.get("image") or series_image,
                "first_air_date": get_season_first_air_date(
                    episodes,
                    season["number"],
                ),
                "max_progress": sum(
                    1
                    for episode in episodes
                    if episode["seasonNumber"] == season["number"]
                ),
            }
            for season in get_official_seasons(response.get("seasons") or [])
        ),
        key=lambda season: season["season_number"],
    )

    max_progress = sum(
        season["max_progress"]
        for season in related_seasons
        if season["season_number"] != 0
    )
    season_count = sum(1 for season in related_seasons if season["season_number"] != 0)

    slug = response.get("slug", media_id)
    synopsis = (
        translation["overview"] or response.get("overview") or "No synopsis available."
    )

    return {
        "media_id": media_id,
        "source": Sources.TVDB.value,
        "source_url": f"https://www.thetvdb.com/series/{slug}",
        "media_type": MediaTypes.ANIME_SERIES.value,
        "title": title,
        "max_progress": max_progress,
        "image": series_image,
        "backdrop": get_backdrop(response.get("artworks")),
        "synopsis": synopsis,
        "genres": get_genres(response.get("genres")),
        "details": {
            "first_air_date": response.get("firstAired") or None,
            "last_air_date": response.get("lastAired") or None,
            "status": (response.get("status") or {}).get("name"),
            "seasons": season_count,
            "episodes": max_progress,
            "runtime": get_runtime(episodes),
            "studios": get_studios(response.get("companies")),
            "country": get_country(response.get("originalCountry")),
            "languages": get_languages(response.get("originalLanguage")),
        },
        "external_links": get_external_links(response.get("remoteIds")),
        "related": {
            "seasons": related_seasons,
        },
    }


def series_cache_key(media_id):
    """Return the cache key of series() for a TVDB series."""
    return f"{Sources.TVDB.value}_{MediaTypes.ANIME.value}_{media_id}"


def series_episodes_cache_key(media_id):
    """Return the cache key of get_series_episodes() for a TVDB series."""
    return f"tvdb_series_episodes_{media_id}"


def series(media_id):
    """Return the metadata for the selected anime series from TheTVDB."""
    cache_key = series_cache_key(media_id)
    data = cache.get(cache_key)

    if data is None:
        access_token = get_access_token()
        if not access_token:
            return None

        headers = {"Authorization": f"Bearer {access_token}"}
        url = f"{BASE_URL}/series/{media_id}/extended"
        params = {"meta": "translations"}

        try:
            response = services.api_request(
                PROVIDER, "GET", url, params=params, headers=headers
            )
        except requests.exceptions.HTTPError as error:
            error_resp = handle_error(error)
            if not (error_resp and error_resp.get("retry")):
                return None
            headers["Authorization"] = f"Bearer {get_access_token()}"
            response = services.api_request(
                PROVIDER, "GET", url, params=params, headers=headers
            )

        data = process_series(response["data"], media_id)
        cache.set(cache_key, data)

    return data


def series_with_seasons(media_id, season_numbers):
    """Return per-season episode metadata, shaped like tmdb.tv_with_seasons()."""
    if not season_numbers:
        return {}

    lang = settings.TMDB_LANG
    episodes = get_series_episodes(media_id)
    series_data = series(media_id)
    title = series_data["title"] if series_data else None
    synopsis = series_data["synopsis"] if series_data else None
    genres = series_data["genres"] if series_data else None
    season_images = {
        season["season_number"]: season["image"]
        for season in (series_data["related"]["seasons"] if series_data else [])
    }

    requested = set(season_numbers)
    translations = get_translations(
        "episodes",
        [episode["id"] for episode in episodes if episode["seasonNumber"] in requested],
        lang,
    )

    data = {}
    for season_number in season_numbers:
        season_episodes = sorted(
            (
                episode
                for episode in episodes
                if episode["seasonNumber"] == season_number
            ),
            key=lambda episode: episode["number"],
        )

        processed_episodes = []
        for episode in season_episodes:
            translation = translations[episode["id"]]
            overview = translation["overview"] or episode.get("overview") or ""
            processed_episodes.append(
                {
                    "media_id": media_id,
                    "media_type": MediaTypes.ANIME_EPISODE.value,
                    "source": Sources.TVDB.value,
                    "season_number": season_number,
                    "episode_number": episode["number"],
                    "air_date": episode.get("aired"),
                    "image": episode.get("image") or settings.IMG_NONE,
                    "title": translation["name"] or episode["name"],
                    "overview": overview,
                    "runtime": episode.get("runtime"),
                },
            )

        data[f"season/{season_number}"] = {
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.ANIME_SEASON.value,
            "media_id": media_id,
            "title": title,
            "season_title": get_season_title(season_number),
            "season_number": season_number,
            "image": season_images.get(season_number, settings.IMG_NONE),
            "backdrop": series_data.get("backdrop", "") if series_data else "",
            "first_air_date": get_season_first_air_date(
                season_episodes,
                season_number,
            ),
            "synopsis": synopsis,
            "genres": genres,
            "max_progress": len(processed_episodes),
            "episodes": processed_episodes,
        }

    return (series_data or {}) | data


def process_episodes(season_metadata, episodes_in_db):
    """Process the episodes for the selected anime season."""
    episodes_metadata = []

    # Convert the queryset to a dictionary for efficient lookups
    tracked_episodes = {}
    for ep in episodes_in_db:
        episode_number = ep.item.episode_number
        if episode_number not in tracked_episodes:
            tracked_episodes[episode_number] = []
        tracked_episodes[episode_number].append(ep)

    for episode in season_metadata["episodes"]:
        episode_number = episode["episode_number"]
        runtime_minutes = episode["runtime"]

        episodes_metadata.append(
            {
                **episode,
                "history": tracked_episodes.get(episode_number, []),
                "runtime": tmdb.get_readable_duration(runtime_minutes),
                "runtime_minutes": runtime_minutes,
            },
        )
    return episodes_metadata


def episode(media_id, season_number, episode_number):
    """Return the metadata for a single episode, shaped like tmdb.episode()."""
    series_metadata = series_with_seasons(media_id, [season_number])
    season_metadata = series_metadata.get(f"season/{season_number}")
    if not season_metadata:
        services.raise_not_found_error(PROVIDER, media_id, "anime")

    for episode_data in season_metadata["episodes"]:
        if episode_data["episode_number"] == int(episode_number):
            return {
                "title": season_metadata["title"],
                "episode_title": episode_data["title"],
                "image": episode_data["image"],
            }

    return services.raise_not_found_error(PROVIDER, media_id, "episode")
