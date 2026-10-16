"""Media and season detail pages, scoring and metadata sync."""

import logging

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from app import helpers, metadata_sync
from app.concerts import display as concert_display
from app.concerts.access import can_edit_shared
from app.models import (
    BasicMedia,
    ConcertEvent,
    MediaTypes,
    Sources,
    Status,
)
from app.providers import eventim, manual, services, tmdb, tvdb

logger = logging.getLogger(__name__)


def _apply_title_language_preference(metadata, user):
    """Swap a metadata dict's title fields to their English variants, in place.

    media_details/season_details render straight from a live provider
    metadata dict (not from an Item), so the display_title template filter
    doesn't apply there - this does the equivalent swap once, in the view,
    before the dict reaches the template. No-op when the user doesn't
    prefer English, or when no English variant was fetched (non-TMDB
    sources, or TMDB content with no English translation entry).
    """
    if user.title_language != "en":
        return metadata
    if metadata.get("title_en"):
        metadata["title"] = metadata["title_en"]
    if metadata.get("season_title_en"):
        metadata["season_title"] = metadata["season_title_en"]
    return metadata


@require_GET
def media_details(request, source, media_type, media_id, title):
    """Return the details page for a media item."""
    if (
        media_type == MediaTypes.CONCERT.value
        and source == Sources.EVENTIM.value
        and not ConcertEvent.objects.filter(
            item__media_id=media_id,
            item__source=source,
            item__media_type=media_type,
        ).exists()
    ):
        # Eventim has no lookup by id: refind an expired product by its title
        eventim.ensure_product(media_id, title.replace("-", " "))
    media_metadata = services.get_media_metadata(media_type, media_id, source)
    _apply_title_language_preference(media_metadata, request.user)

    user_medias = BasicMedia.objects.filter_media_prefetch(
        request.user,
        media_id,
        media_type,
        source,
    )
    current_instance = user_medias[0] if user_medias else None

    if current_instance is not None:
        helpers.refresh_item_image_if_missing(
            current_instance.item, media_metadata.get("image")
        )

    # Enrich related items with user tracking data
    if "related" in media_metadata:
        media_metadata["related"]["seasons"] = helpers.filter_hidden_specials(
            media_metadata["related"].get("seasons"),
            request.user,
        )

    if media_metadata.get("related"):
        for section_name, related_items in media_metadata["related"].items():
            if related_items:
                media_metadata["related"][section_name] = (
                    helpers.enrich_items_with_user_data(
                        request, related_items, section_name
                    )
                )

    if media_type in ["tv", "movie"]:
        watch_providers = tmdb.filter_providers(
            media_metadata.get("providers"), request.user.watch_provider_region
        )
    else:
        watch_providers = None

    concert = None
    if media_type == MediaTypes.CONCERT.value:
        concert = _concert_context(request, media_metadata, current_instance)

    context = {
        "concert": concert,
        "media": media_metadata,
        "media_type": media_type,
        "user_medias": user_medias,
        "current_instance": current_instance,
        "watch_providers": watch_providers,
        "watch_provider_region": request.user.watch_provider_region,
    }
    return render(request, "app/media_details.html", context)


def _concert_context(request, media_metadata, current_instance):
    """Build the concert block of the details page."""
    concert = concert_display.detail_context(media_metadata, request.user.date_format)
    media_metadata["details"] = concert_display.details_card(media_metadata)
    if current_instance is not None:
        if current_instance.status == Status.PLANNING.value and not concert["upcoming"]:
            concert["confirm"] = [current_instance]
        concert["can_edit"] = can_edit_shared(request.user, current_instance.item_id)
    return concert


@require_GET
def season_details(request, *, source, media_type, media_id, title, season_number):  # noqa: ARG001 For URL
    """Return the details page for a season."""
    is_anime = media_type == MediaTypes.ANIME_SERIES.value
    season_media_type = (
        MediaTypes.ANIME_SEASON.value if is_anime else MediaTypes.SEASON.value
    )

    series_metadata = services.get_media_metadata(
        "anime_series_with_seasons" if is_anime else "tv_with_seasons",
        media_id,
        source,
        [season_number],
    )
    season_metadata = series_metadata[f"season/{season_number}"]
    _apply_title_language_preference(series_metadata, request.user)
    _apply_title_language_preference(season_metadata, request.user)

    if "related" in series_metadata:
        series_metadata["related"]["seasons"] = helpers.filter_hidden_specials(
            series_metadata["related"].get("seasons"),
            request.user,
        )

    user_medias = BasicMedia.objects.filter_media_prefetch(
        request.user,
        media_id,
        season_media_type,
        source,
        season_number=season_number,
    )

    current_instance = user_medias[0] if user_medias else None
    episodes_in_db = current_instance.episodes.all() if current_instance else []

    if current_instance is not None:
        helpers.refresh_item_image_if_missing(
            current_instance.item, season_metadata.get("image")
        )

    if is_anime:
        season_metadata["episodes"] = tvdb.process_episodes(
            season_metadata,
            episodes_in_db,
        )
    elif source == Sources.MANUAL.value:
        season_metadata["episodes"] = manual.process_episodes(
            season_metadata,
            episodes_in_db,
        )
    else:
        season_metadata["episodes"] = tmdb.process_episodes(
            season_metadata,
            episodes_in_db,
        )

    # Enrich related items with user tracking data
    if season_metadata.get("related"):
        for section_name, related_items in season_metadata["related"].items():
            if related_items:
                season_metadata["related"][section_name] = (
                    helpers.enrich_items_with_user_data(
                        request,
                        related_items,
                        section_name,
                    )
                )

    context = {
        "media": season_metadata,
        "tv": series_metadata,
        "media_type": season_media_type,
        "user_medias": user_medias,
        "current_instance": current_instance,
        "watch_providers": (
            None
            if is_anime
            else tmdb.filter_providers(
                season_metadata.get("providers"), request.user.watch_provider_region
            )
        ),
        "watch_provider_region": request.user.watch_provider_region,
    }
    return render(request, "app/media_details.html", context)


@require_POST
def update_media_score(request, media_type, instance_id):
    """Update the user's score for a media item."""
    media = helpers.get_owned_media_or_404(request, media_type, instance_id)

    score = float(request.POST.get("score"))
    media.score = score
    media.save()
    logger.info(
        "%s score updated to %s",
        media,
        score,
    )

    return JsonResponse(
        {
            "success": True,
            "score": score,
        },
    )


@require_POST
def sync_metadata(request, source, media_type, media_id, season_number=None):
    """Refresh the metadata for a media item."""
    if source == Sources.MANUAL.value:
        msg = "Manual items cannot be synced."
        messages.error(request, msg)
        return HttpResponse(
            msg,
            status=400,
            headers={"HX-Redirect": request.POST.get("next", "/")},
        )

    try:
        title = metadata_sync.sync_item(source, media_type, media_id, season_number)
    except metadata_sync.SyncTooSoonError as error:
        messages.error(request, str(error))
        logger.error(error)  # noqa: TRY400 expected, no traceback needed
    else:
        msg = f"{title} was synced to {Sources(source).label} successfully."
        messages.success(request, msg)

    if request.headers.get("HX-Request"):
        return HttpResponse(
            status=204,
            headers={
                "HX-Redirect": request.POST["next"],
            },
        )
    return helpers.redirect_back(request)
