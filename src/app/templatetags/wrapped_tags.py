"""Template filters for the Wrapped story."""

import datetime as dt

from django import template
from django.conf import settings
from django.utils import dateformat, formats
from django.utils.dateparse import parse_date, parse_datetime

register = template.Library()

TYPE_LABELS = {
    "episodes": ("episode", "episodes"),
    "shows": ("show", "shows"),
    "movies": ("movie", "movies"),
    "anime": ("anime", "anime"),
    "games": ("game", "games"),
    "books": ("book", "books"),
    "comics": ("comic", "comics"),
    "manga": ("manga", "manga"),
    "boardgames": ("board game", "board games"),
}


@register.filter
def whole_hours(minutes):
    """Return whole hours in ``minutes`` (rounded down)."""
    return int(minutes or 0) // 60


@register.filter
def thousands(number):
    """Return an integer with thousands separators: 1234 -> "1,234"."""
    return f"{int(number or 0):,}"


@register.filter
def short_duration(minutes):
    """Return minutes as "12h", or "45m" under an hour."""
    minutes = int(minutes or 0)
    if minutes < 60:  # noqa: PLR2004
        return f"{minutes}m"
    return f"{minutes // 60:,}h"


@register.filter
def percent(share):
    """Return a 0..1 share as a whole percentage."""
    return round((share or 0) * 100)


@register.filter
def iso_date(value):
    """Parse a Wrapped ``YYYY-MM-DD`` or ``YYYY-MM-DD HH:MM`` string."""
    if not value:
        return None
    return parse_datetime(value) or parse_date(value)


@register.filter
def month_name(month):
    """Return the full month name for a month number (1-12)."""
    return dateformat.format(dt.date(2000, int(month), 1), "F")


@register.filter
def hour_label(hour, user):
    """Return an hour of the day in the user's time format."""
    return formats.time_format(dt.time(int(hour)), user.time_format)


@register.filter
def local_time(value, user):
    """Return the time of a naive local datetime in the user's time format."""
    return formats.time_format(value, user.time_format)


@register.filter
def type_label(key, count):
    """Return the singular or plural label of a ``by_type`` key."""
    singular, plural = TYPE_LABELS.get(key, (key, key))
    return singular if count == 1 else plural


@register.filter
def poster(url):
    """Return a usable poster URL, or "" for missing images."""
    if not url or url == settings.IMG_NONE:
        return ""
    return url


@register.filter
def clock_bars(hours):
    """Return the 24 hourly counts as bar heights relative to the peak."""
    peak = max(hours) if hours else 0
    return [
        {
            "hour": hour,
            "height": round(count / peak * 100) if peak else 0,
            "is_peak": peak > 0 and count == peak,
        }
        for hour, count in enumerate(hours)
    ]


@register.filter
def bar_widths(rows):
    """Add a ``width`` (0-100, relative to the largest share) to share rows."""
    top = max((row["share"] for row in rows), default=0)
    return [
        {**row, "width": round(row["share"] / top * 100) if top else 0} for row in rows
    ]
