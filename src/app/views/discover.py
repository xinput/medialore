"""Discover page: a shell of lazy rows, each loaded over htmx."""

import logging

from django.apps import apps
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from app import tracking
from app.discover import anime
from app.discover.anime import TrackKey
from app.discover.rows import (
    RowNotFound,
    build_row,
    card_extra,
    country_name,
    row_specs,
    watch_region,
)
from app.models import MediaTypes, Sources, Status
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
    region = watch_region(request.user)
    context = {
        "key": key,
        "cards": cards,
        # Without a region there are no providers to show: skip the lazy
        # per-card requests.
        "lazy_extra": region is not None,
    }
    if not cards and key.startswith("netflix-") and region:
        context["empty_message"] = f"No Netflix top 10 for {country_name(region)} yet"
    return render(request, "app/components/discover_row.html", context)


PLANNABLE_MEDIA_TYPES = {MediaTypes.MOVIE.value, MediaTypes.TV.value}
PLAN_BUTTON_TEMPLATE = "app/components/discover_plan_button.html"
CARD_EXTRA_TEMPLATE = "app/components/discover_card_extra.html"


@require_GET
def discover_card_extra(request, media_type, media_id):
    """Return one card's year and provider logos, loaded when it scrolls in.

    A TMDB failure renders an empty fragment so the card simply stays bare.
    """
    if media_type not in PLANNABLE_MEDIA_TYPES or media_id == 0:
        return HttpResponseBadRequest("Invalid media_type or media_id")
    try:
        card = card_extra(request.user, media_type, str(media_id))
    except RowNotFound as error:
        raise Http404 from error
    return render(request, CARD_EXTRA_TEMPLATE, {"card": card})


def _tracked_status(user, keys: list[TrackKey]) -> str | None:
    """Return the status of the user's newest entry for the first tracked key."""
    for source, media_type, media_id in keys:
        model = apps.get_model(app_label="app", model_name=media_type)
        status = (
            model.objects.filter(
                user=user,
                item__source=source,
                item__media_type=media_type,
                item__media_id=media_id,
            )
            .order_by("-created_at")
            .values_list("status", flat=True)
            .first()
        )
        if status:
            return status
    return None


@require_POST
def discover_plan(request):
    """Add a Discover title to Planning unless the user already tracks it.

    The POST carries a TMDB media_type (movie or tv) and media_id. The title is
    created under the key the user would track it with (MAL anime or TVDB
    anime series for mapped anime). A title already tracked under that key or
    its TMDB key is left untouched and its status is shown instead.
    """
    media_type = request.POST.get("media_type", "")
    raw_id = request.POST.get("media_id", "")
    if (
        media_type not in PLANNABLE_MEDIA_TYPES
        or not raw_id.isascii()
        or not raw_id.isdigit()
        or int(raw_id) == 0
    ):
        return HttpResponseBadRequest("Invalid media_type or media_id")
    tmdb_id = str(int(raw_id))

    context = {"media_type": media_type, "media_id": tmdb_id}
    index: dict[str, TrackKey] = {}
    if request.user.anime_enabled:
        # Unlike row rendering, a write must not fall back to the TMDB key:
        # that would file an anime title as a TMDB movie or show for good.
        try:
            index = anime.anime_index()
        except Exception:
            logger.warning(
                "Anime mapping unavailable; not adding %s:%s to planning",
                media_type,
                tmdb_id,
                exc_info=True,
            )
            return render(request, PLAN_BUTTON_TEMPLATE, {**context, "failed": True})
    track_key = anime.key_from_index(index, media_type, tmdb_id)
    tmdb_key = (Sources.TMDB.value, media_type, tmdb_id)
    keys = [track_key] if track_key == tmdb_key else [track_key, tmdb_key]

    status = _tracked_status(request.user, keys)
    if status:
        return render(request, PLAN_BUTTON_TEMPLATE, {**context, "status": status})

    source, track_type, track_id = track_key
    try:
        with transaction.atomic():
            instance = tracking.new_media_instance(
                request.user,
                media_type=track_type,
                media_id=track_id,
                source=source,
            )
            instance.status = Status.PLANNING.value
            instance.save()
    except (ProviderAPIError, IntegrityError) as error:
        # An IntegrityError usually means a concurrent request created the
        # entry first; show what it made. Anything else offers a retry.
        status = None
        if isinstance(error, IntegrityError):
            status = _tracked_status(request.user, keys)
        if status:
            logger.info("%s was added to planning concurrently", track_key)
            return render(request, PLAN_BUTTON_TEMPLATE, {**context, "status": status})
        logger.warning(
            "Discover could not add %s to planning", track_key, exc_info=True
        )
        return render(request, PLAN_BUTTON_TEMPLATE, {**context, "failed": True})

    logger.info("%s added to planning from Discover", instance)
    return render(
        request,
        PLAN_BUTTON_TEMPLATE,
        {**context, "status": Status.PLANNING.value, "added": True},
    )
