"""Wrapped page."""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from app.wrapped import cache as wrapped_cache
from app.wrapped.build import is_empty
from app.wrapped.time_machine import time_machine

MIN_YEAR = 1900
FACT_SHOWS = 3
DECEMBER = 12
MINUTES_PER_HOUR = 60
MINUTES_PER_DAY = 24 * MINUTES_PER_HOUR
MIN_DAYS_LINE = 2
WRAPPED_CARD_MONTHS = {DECEMBER, 1}

# Slides after the show facts, in story order, each shown when its field
# has data (None or an empty list hides it).
LATER_SLIDES = (
    "top_shows",
    "top_movies",
    "games_books",
    "binge_day",
    "streak",
    "clock",
    "era",
    "top_rated",
)


def _slide(slide_id, template=None, **extra):
    return {
        "id": slide_id,
        "template": f"app/wrapped/slides/{template or slide_id}.html",
        **extra,
    }


def _hours_extra(data):
    """Return the hours slide's last-year comparison and full days."""
    minutes = data["hours"]["minutes"]
    previous = data["previous_year_minutes"]
    compare = None
    if previous:
        diff = minutes // MINUTES_PER_HOUR - previous // MINUTES_PER_HOUR
        compare = {"hours": abs(diff), "more": diff > 0, "same": diff == 0}
    days = minutes // MINUTES_PER_DAY
    return {"compare": compare, "days": days if days >= MIN_DAYS_LINE else None}


def story_slides(data):
    """Return the slides to play for a Wrapped data dict, in order.

    The time machine placeholder sits between the last of these and
    ``summary``; the template places it.
    """
    slides = [_slide("intro")]
    if data["first"]:
        slides.append(_slide("first"))
    if data["hours"]:
        slides.append(_slide("hours", **_hours_extra(data)))
    slides.extend(_slide(field) for field in ("by_type", "genres") if data[field])
    shows = data["top_shows"][:FACT_SHOWS]
    for rank in range(len(shows), 0, -1):
        show = shows[rank - 1]
        if show.get("fact"):
            slides.append(
                _slide(f"show_fact_{rank}", "show_fact", show=show, rank=rank),
            )
    slides.extend(_slide(field) for field in LATER_SLIDES if data[field])
    slides.append(_slide("summary"))
    return slides


def wrapped_card_year(today=None):
    """Return the year Home offers a Wrapped card for, or ``None``.

    December shows the year that is ending, January the one that just ended.
    """
    today = today or timezone.localdate()
    if today.month not in WRAPPED_CARD_MONTHS:
        return None
    return today.year if today.month == DECEMBER else today.year - 1


@login_required
@require_GET
def wrapped(request, year=None):
    """Return the yearly Wrapped page of the current user."""
    current_year = timezone.localdate().year
    if year is None:
        year = current_year
    if year < MIN_YEAR or year > current_year:
        raise Http404

    data = wrapped_cache.get_year(request.user, year)
    empty = is_empty(data)
    slides = [] if empty else story_slides(data)
    active_years = wrapped_cache.active_years(request.user)
    return render(
        request,
        "app/wrapped.html",
        {
            "year": year,
            "data": data,
            "is_empty": empty,
            "active_years": active_years,
            "other_years": [y for y in active_years if y != year],
            "slides": slides,
        },
    )


@login_required
@require_GET
def wrapped_time_machine(request, year):
    """Return the time machine slides (htmx partial) of the current user."""
    if year < MIN_YEAR or year > timezone.localdate().year:
        raise Http404
    entries = time_machine(request.user, year)
    if not entries:
        return HttpResponse()
    return render(
        request,
        "app/wrapped/time_machine.html",
        {"year": year, "entries": entries},
    )
