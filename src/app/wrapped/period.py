"""Year boundaries for Wrapped, in the server's local time."""

import datetime as dt
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def server_timezone():
    """Return the server timezone (``settings.TIME_ZONE``), never a user's."""
    return ZoneInfo(settings.TIME_ZONE)


def year_range(year, now=None):
    """Return ``(start, end, partial)`` for ``year`` in the server timezone.

    The range is ``[Jan 1 00:00, Jan 1 next year 00:00)`` local time. A year
    that has not ended yet is ``partial`` and ends at ``now`` instead (a year
    that has not started yet is an empty range).
    """
    tz = server_timezone()
    start = dt.datetime(year, 1, 1, tzinfo=tz)
    end = dt.datetime(year + 1, 1, 1, tzinfo=tz)
    now = now or timezone.now()

    if now < end:
        return start, max(now, start), True
    return start, end, False
