"""Wrapped page."""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from app.wrapped import cache as wrapped_cache

MIN_YEAR = 1900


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
    return render(
        request,
        "app/wrapped.html",
        {
            "year": year,
            "data": data,
            "is_empty": not data["by_type"] and data["first"] is None,
            "active_years": wrapped_cache.active_years(request.user),
        },
    )
