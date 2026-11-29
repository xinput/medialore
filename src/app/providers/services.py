import contextvars
import logging
import re
import time
from contextlib import contextmanager

import requests
from defusedxml import ElementTree
from django.conf import settings
from pyrate_limiter import RedisBucket
from redis import Redis
from requests.adapters import HTTPAdapter
from requests_ratelimiter import LimiterAdapter, LimiterSession

from app.models import MediaTypes, Sources
from app.providers import (
    anime_metadata,
    bgg,
    comicvine,
    hardcover,
    igdb,
    mal,
    mangaupdates,
    manual,
    openlibrary,
    tmdb,
    tvdb,
)

logger = logging.getLogger(__name__)


def get_redis_client():
    """Return a Redis client."""
    if settings.TESTING:
        import fakeredis  # noqa: PLC0415

        return fakeredis.FakeRedis()
    return Redis.from_url(settings.REDIS_URL)


redis_db = get_redis_client()
bucket_key = f"{settings.REDIS_PREFIX}_api" if settings.REDIS_PREFIX else "api"

session = LimiterSession(
    per_second=5,
    bucket_class=RedisBucket,
    bucket_kwargs={"redis": redis_db, "bucket_key": bucket_key},
)

session.mount("http://", HTTPAdapter(max_retries=3))
session.mount("https://", HTTPAdapter(max_retries=3))

session.mount(
    "https://api.myanimelist.net/v2",
    LimiterAdapter(per_minute=30),
)
session.mount(
    "https://graphql.anilist.co",
    LimiterAdapter(per_minute=85),
)
session.mount(
    "https://api.igdb.com/v4",
    LimiterAdapter(per_second=3),
)
session.mount(
    "https://api.tvmaze.com",
    LimiterAdapter(per_second=2),
)
session.mount(
    "https://comicvine.gamespot.com/api",
    LimiterAdapter(per_hour=190),
)
session.mount(
    "https://openlibrary.org",
    LimiterAdapter(per_minute=20),
)
session.mount(
    "https://api.hardcover.app/v1/graphql",
    LimiterAdapter(per_minute=50),
)
session.mount(
    "https://boardgamegeek.com/xmlapi2",
    LimiterAdapter(per_second=2),
)
session.mount(
    "https://api4.thetvdb.com",
    LimiterAdapter(per_minute=120),
)


RATE_LIMIT_MAX_ATTEMPTS = 5
RATE_LIMIT_DEFAULT_WAIT_SECONDS = 5
RATE_LIMIT_MAX_WAIT_SECONDS = 30

# Query strings can carry API keys (TMDB sends api_key as a parameter).
_QUERY_STRING_RE = re.compile(r"\?[^\s'\")]*")


class ProviderAPIError(Exception):
    """Exception raised when a provider API fails to respond."""

    def __init__(self, provider, error, details=None):
        """Initialize the exception with the provider name."""
        self.provider = provider
        response = getattr(error, "response", None)
        self.status_code = getattr(response, "status_code", None)
        try:
            provider_label = Sources(provider).label
        except ValueError:
            provider_label = provider.title()

        error_text = getattr(response, "text", None)
        if error_text is None:
            error_text = _QUERY_STRING_RE.sub("?<redacted>", str(error))
        logger.error("%s error: %s", provider_label, error_text)

        message = f"There was an error contacting the {provider_label} API"
        if self.status_code is None:
            message += " (network error)"
        else:
            message += f" (HTTP {self.status_code})"
        if details:
            message += f": {details}"
        message += ". Check the logs for more details."
        super().__init__(message)


class MetadataNotCachedError(ProviderAPIError):
    """Raised instead of an API request while cache_only() is active."""

    def __init__(self, provider, url):
        """Store the provider; this is expected, so nothing is logged."""
        self.provider = provider
        self.status_code = None
        Exception.__init__(self, f"{provider} metadata for {url} is not cached")


_cache_only = contextvars.ContextVar("provider_cache_only", default=False)


@contextmanager
def cache_only():
    """Serve provider metadata from the cache only, without API requests.

    Pages that must render fast (Home) use this: a cache miss raises
    MetadataNotCachedError instead of waiting for the provider, and the
    page loads the missing part after it is shown.
    """
    token = _cache_only.set(True)
    try:
        yield
    finally:
        _cache_only.reset(token)


def is_cache_only():
    """Return whether cache_only() is active in the current context."""
    return _cache_only.get()


def raise_not_found_error(provider, media_id, media_type="item"):
    """
    Raise a 404 ProviderAPIError for when a media item is not found.

    Args:
        provider: The provider source value (e.g., Sources.COMICVINE.value)
        media_id: The media ID that was not found
        media_type: The type of media (e.g., "comic", "game", "book")
    """
    error_msg = f"{media_type.capitalize()} with ID {media_id} not found"
    logger.error("%s: %s", provider, error_msg)

    # Create a mock 404 error response
    mock_response = type(
        "obj",
        (object,),
        {
            "status_code": 404,
            "text": error_msg,
        },
    )()
    mock_error = requests.exceptions.HTTPError(response=mock_response)

    raise ProviderAPIError(provider, mock_error, error_msg)


def api_request(
    provider,
    method,
    url,
    *,
    params=None,
    data=None,
    headers=None,
    response_format="json",
):
    """Make a request to the API and return the response.

    Args:
        provider: Provider identifier for error messages
        method: HTTP method ("GET" or "POST")
        url: Request URL
        params: Query params for GET, JSON body for POST
        data: Raw data for POST
        headers: Request headers
        response_format: "json" (default) or "xml" for XML parsing

    Returns:
        Parsed JSON dict or ElementTree for XML
    """
    if _cache_only.get():
        raise MetadataNotCachedError(provider, url)

    request_kwargs = {
        "url": url,
        "headers": headers,
        "timeout": settings.REQUEST_TIMEOUT,
    }
    if method == "GET":
        request_kwargs["params"] = params
        request_func = session.get
    elif method == "POST":
        request_kwargs["data"] = data
        request_kwargs["json"] = params
        request_func = session.post
    else:
        msg = f"Unsupported HTTP method: {method}"
        raise ValueError(msg)

    for attempt in range(1, RATE_LIMIT_MAX_ATTEMPTS + 1):
        try:
            response = request_func(**request_kwargs)
            response.raise_for_status()

            if response_format == "xml":
                return ElementTree.fromstring(response.text)
            return response.json()

        except requests.exceptions.HTTPError as error:
            # Providers map HTTP status codes in their own handle_error.
            rate_limited = (
                error.response.status_code == requests.codes.too_many_requests
            )
            if not rate_limited or attempt == RATE_LIMIT_MAX_ATTEMPTS:
                raise error from None

            seconds_to_wait = _retry_after_seconds(error.response)
            logger.warning(
                "%s rate limited, retrying in %s seconds (attempt %s of %s)",
                provider,
                seconds_to_wait,
                attempt,
                RATE_LIMIT_MAX_ATTEMPTS,
            )
            time.sleep(seconds_to_wait)

        except (
            requests.exceptions.RequestException,
            ValueError,
            ElementTree.ParseError,
        ) as error:
            # Timeouts, connection errors and unparseable bodies.
            raise ProviderAPIError(provider, error) from error

    # Unreachable: the last attempt either returns or raises.
    msg = "api_request retry loop exited without a result"
    raise RuntimeError(msg)


def _retry_after_seconds(response):
    """Return how long to wait before retrying a 429, capped."""
    retry_after = response.headers.get("Retry-After")
    try:
        seconds = int(retry_after)
    except (TypeError, ValueError):
        # Missing, or an HTTP-date: fall back to the default wait.
        seconds = RATE_LIMIT_DEFAULT_WAIT_SECONDS
    return min(max(seconds, 0) + 3, RATE_LIMIT_MAX_WAIT_SECONDS)


def get_media_metadata(
    media_type,
    media_id,
    source,
    season_numbers=None,
    episode_number=None,
):
    """Return the metadata for the selected media."""
    if source == Sources.MANUAL.value:
        if media_type == MediaTypes.SEASON.value:
            return manual.season(media_id, season_numbers[0])
        if media_type == MediaTypes.EPISODE.value:
            return manual.episode(media_id, season_numbers[0], episode_number)
        if media_type == "tv_with_seasons":
            media_type = MediaTypes.TV.value
        return manual.metadata(media_id, media_type)

    metadata_retrievers = {
        MediaTypes.ANIME.value: lambda: (
            {**tmdb.movie(media_id), "media_type": MediaTypes.ANIME.value}
            if source == Sources.TMDB.value
            else mal.anime(media_id)
        ),
        MediaTypes.ANIME_SERIES.value: lambda: anime_metadata.series(media_id),
        "anime_series_with_seasons": lambda: anime_metadata.series_with_seasons(
            media_id,
            season_numbers,
        ),
        MediaTypes.ANIME_SEASON.value: lambda: anime_metadata.series_with_seasons(
            media_id,
            season_numbers,
        )[f"season/{season_numbers[0]}"],
        MediaTypes.ANIME_EPISODE.value: lambda: anime_metadata.episode(
            media_id,
            season_numbers[0],
            episode_number,
        ),
        MediaTypes.MANGA.value: lambda: (
            mangaupdates.manga(media_id)
            if source == Sources.MANGAUPDATES.value
            else mal.manga(media_id)
        ),
        MediaTypes.TV.value: lambda: tmdb.tv(media_id),
        "tv_with_seasons": lambda: tmdb.tv_with_seasons(media_id, season_numbers),
        MediaTypes.SEASON.value: lambda: tmdb.tv_with_seasons(media_id, season_numbers)[
            f"season/{season_numbers[0]}"
        ],
        MediaTypes.EPISODE.value: lambda: tmdb.episode(
            media_id,
            season_numbers[0],
            episode_number,
        ),
        MediaTypes.MOVIE.value: lambda: tmdb.movie(media_id),
        MediaTypes.GAME.value: lambda: igdb.game(media_id),
        MediaTypes.BOOK.value: lambda: (
            hardcover.book(media_id)
            if source == Sources.HARDCOVER.value
            else openlibrary.book(media_id)
        ),
        MediaTypes.COMIC.value: lambda: comicvine.comic(media_id),
        MediaTypes.BOARDGAME.value: lambda: bgg.boardgame(media_id),
    }
    return metadata_retrievers[media_type]()


def search(media_type, query, page, source=None):
    """Search for media based on the query and return the results."""
    search_handlers = {
        MediaTypes.MANGA.value: lambda: (
            mangaupdates.search(query, page)
            if source == Sources.MANGAUPDATES.value
            else mal.search(media_type, query, page)
        ),
        MediaTypes.ANIME.value: lambda: mal.search(media_type, query, page),
        MediaTypes.ANIME_SERIES.value: lambda: tvdb.search(query, page),
        MediaTypes.TV.value: lambda: tmdb.search(media_type, query, page),
        MediaTypes.MOVIE.value: lambda: tmdb.search(media_type, query, page),
        MediaTypes.SEASON.value: lambda: tmdb.search(MediaTypes.TV.value, query, page),
        MediaTypes.EPISODE.value: lambda: tmdb.search(MediaTypes.TV.value, query, page),
        MediaTypes.GAME.value: lambda: igdb.search(query, page),
        MediaTypes.BOOK.value: lambda: (
            openlibrary.search(query, page)
            if source == Sources.OPENLIBRARY.value
            else hardcover.search(query, page)
        ),
        MediaTypes.COMIC.value: lambda: comicvine.search(query, page),
        MediaTypes.BOARDGAME.value: lambda: bgg.search(query, page),
    }
    return search_handlers[media_type]()
