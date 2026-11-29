"""Project-wide pytest configuration.

Tests must not depend on the outside world by default:

- Every test replays its third-party HTTP traffic from a VCR cassette in the
  ``cassettes/`` directory next to its module (pytest-recording). Cassettes
  are recorded once with ``pytest --record-mode=once`` and committed.
- Outside of recording, outbound network access is blocked for the whole
  session, so a request missing from a cassette fails fast instead of silently
  reaching a live API. Only loopback connections (the Playwright live server,
  a local database) are allowed.
- Tests that must talk to a live API are marked ``@pytest.mark.network`` and
  excluded from the default run, see ``pytest.ini``.
"""

import functools
import ipaddress
import json
import socket
from pathlib import Path

import pytest
from django.core.cache import cache

# Subset of the AniBridge mapping release (about 9 MB) holding only the
# entries the test suite looks up. Regenerate it when a test needs more.
ANIBRIDGE_FIXTURE = (
    Path(__file__).resolve().parent
    / "app"
    / "tests"
    / "mock_data"
    / "anibridge_mappings.json"
)

LOOPBACK_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost"}
UNMOCKED_MARKERS = ("network", "browser")

# API credentials that must never end up in a committed cassette.
FILTERED_HEADERS = [
    ("authorization", "REDACTED"),
    ("x-mal-client-id", "REDACTED"),
    ("client-id", "REDACTED"),
    ("cookie", None),
    ("set-cookie", None),
]
FILTERED_PARAMETERS = [
    ("api_key", "REDACTED"),
    ("apikey", "REDACTED"),
    ("key", "REDACTED"),
    ("client_id", "REDACTED"),
    ("client_secret", "REDACTED"),
    ("access_token", "REDACTED"),
]

# Tokens issued by login endpoints (TVDB, Twitch) in JSON response bodies.
FILTERED_RESPONSE_KEYS = {"token", "access_token", "refresh_token"}

_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to reach a non-loopback host."""


def _is_loopback(host):
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode()
    host = str(host)
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _guarded_getaddrinfo(host, *args, **kwargs):
    if not _is_loopback(host):
        msg = f"Network access blocked in tests: {host!r}"
        raise NetworkBlockedError(msg)
    return _real_getaddrinfo(host, *args, **kwargs)


def _guarded_connect(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not _is_loopback(
        address[0],
    ):
        msg = f"Network access blocked in tests: {address!r}"
        raise NetworkBlockedError(msg)
    return _real_connect(sock, address)


def _is_recording(config):
    return config.getoption("--record-mode", default="none") != "none"


def pytest_configure(config):
    """Block outbound network for the session unless cassettes are recorded."""
    if not _is_recording(config):
        socket.getaddrinfo = _guarded_getaddrinfo
        socket.socket.connect = _guarded_connect


def pytest_unconfigure(config):  # noqa: ARG001
    """Restore the real socket functions."""
    socket.getaddrinfo = _real_getaddrinfo
    socket.socket.connect = _real_connect


def pytest_collection_modifyitems(items):
    """Replay HTTP traffic from cassettes for every mocked test."""
    for item in items:
        if not any(item.get_closest_marker(name) for name in UNMOCKED_MARKERS):
            item.add_marker(pytest.mark.vcr)


@pytest.fixture(autouse=True)
def _allow_network_for_live_tests(request, monkeypatch):
    """Give tests marked network real sockets."""
    if request.node.get_closest_marker("network"):
        monkeypatch.setattr(socket, "getaddrinfo", _real_getaddrinfo)
        monkeypatch.setattr(socket.socket, "connect", _real_connect)


@functools.cache
def _anibridge_mappings():
    return json.loads(ANIBRIDGE_FIXTURE.read_text())


@pytest.fixture(autouse=True)
def _isolated_cache():
    """Start every test with an empty cache.

    Provider responses are cached, so without this a test's HTTP traffic would
    depend on which tests ran before it in the same process, and cassettes
    recorded in one order would miss requests when replayed in another.

    Every test starts with the trimmed AniBridge mapping fixture cached, so
    anime detection never downloads the full mapping release.
    """
    from app.providers import anime_mappings  # noqa: PLC0415 needs Django set up

    cache.clear()
    cache.set(anime_mappings.CACHE_KEY, _anibridge_mappings())
    yield
    cache.clear()


def _redact_tokens(value):
    if isinstance(value, dict):
        return {
            key: "REDACTED" if key in FILTERED_RESPONSE_KEYS else _redact_tokens(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_tokens(item) for item in value]
    return value


def _scrub_response(response):
    """Remove issued tokens from recorded JSON responses."""
    body = response["body"].get("string")
    if not body:
        return response
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return response
    redacted = _redact_tokens(data)
    if redacted != data:
        encoded = json.dumps(redacted)
        response["body"]["string"] = (
            encoded.encode() if isinstance(body, bytes) else encoded
        )
    return response


@pytest.fixture(autouse=True)
def _sequential_anime_metadata(monkeypatch):
    """Merge MAL data and fetch TVDB translations on one worker thread.

    vcrpy is not thread-safe: with several concurrent requests it drops some
    of them while recording, and replay then misses them. One worker keeps
    the requests sequential and in a stable order.
    """
    from app.providers import anime_metadata, tvdb  # noqa: PLC0415 needs Django set up

    monkeypatch.setattr(anime_metadata, "MAX_WORKERS", 1)
    monkeypatch.setattr(tvdb, "TRANSLATION_FETCH_WORKERS", 1)


@pytest.fixture(scope="module")
def vcr_config():
    """Configure cassette recording and replay."""
    return {
        "filter_headers": FILTERED_HEADERS,
        "filter_query_parameters": FILTERED_PARAMETERS,
        "filter_post_data_parameters": FILTERED_PARAMETERS,
        "decode_compressed_response": True,
        "before_record_response": _scrub_response,
        "ignore_localhost": True,
    }
