"""Discover page: a shell of lazy rows, each loaded over htmx."""

import logging

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from app.discover.rows import RowNotFound, build_row, row_specs
from app.providers.services import ProviderAPIError

logger = logging.getLogger(__name__)


@require_GET
def discover(request):
    """Return the Discover page with one placeholder per row."""
    layout = row_specs(request.user)
    return render(request, "app/discover.html", {"layout": layout})


@require_GET
def discover_row(request, key):
    """Return the cards for one Discover row, or a retry prompt."""
    try:
        cards = build_row(request.user, key)
    except RowNotFound as error:
        raise Http404 from error
    except ProviderAPIError:
        logger.warning("Discover row %s failed to load", key, exc_info=True)
        return render(
            request,
            "app/components/discover_row.html",
            {"key": key, "failed": True},
        )
    return render(
        request,
        "app/components/discover_row.html",
        {"key": key, "cards": cards},
    )
