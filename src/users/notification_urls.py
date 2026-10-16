"""Keep users' Apprise notification URLs away from internal hosts (SSRF).

Apprise services with a ``host`` template token (json://, form://, ntfy://,
gotify:// and so on) connect to whatever host the URL names. A regular user
could point one at the Redis container or a cloud metadata address and make
the server send requests there. Those URLs must resolve to public addresses.
Services with a fixed API (Telegram, Discord, Pushover, ...) are not affected.

Superusers run the instance and may notify internal services such as a LAN
ntfy or Gotify server.
"""

import ipaddress
import logging
import socket

import apprise

logger = logging.getLogger(__name__)


def _resolve_ips(host):
    """Return the addresses a host name resolves to, or [] if it does not."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    return [info[4][0] for info in infos]


def _is_public(address):
    try:
        return ipaddress.ip_address(address.split("%", 1)[0]).is_global
    except ValueError:
        return False


def is_internal_url(url):
    """Return True if an Apprise URL targets a non-public host."""
    plugin = apprise.Apprise.instantiate(url)
    if not plugin or "host" not in getattr(plugin, "template_tokens", {}):
        return False
    host = getattr(plugin, "host", None)
    if not host:
        return False
    # A name that does not resolve cannot be reached either (ntfy://topic
    # without a host is ntfy.sh). Check again at send time for DNS changes.
    return any(not _is_public(ip) for ip in _resolve_ips(host))


def allowed_notification_urls(user, urls):
    """Return the URLs this user may send to, logging the dropped ones."""
    if user.is_superuser:
        return list(urls)
    allowed = []
    for url in urls:
        if is_internal_url(url):
            logger.warning(
                "Skipping notification URL of %s: it targets an internal host",
                user.username,
            )
        else:
            allowed.append(url)
    return allowed
