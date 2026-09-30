"""Activity History modal and deleting history records or plays."""

import logging

from django.apps import apps
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from app import history_processor
from app.models import (
    AnimeEpisode,
    BasicMedia,
    Episode,
    MediaTypes,
)

logger = logging.getLogger(__name__)


@require_GET
def history_modal(
    request,
    *,
    source,
    media_type,
    media_id,
    season_number=None,
    episode_number=None,
):
    """Return the history page for a media item."""
    return _render_history_modal(
        request,
        source=source,
        media_type=media_type,
        media_id=media_id,
        season_number=season_number,
        episode_number=episode_number,
        return_url=request.GET["return_url"],
    )


EPISODE_PLAY_MODELS = {
    MediaTypes.EPISODE.value: Episode,
    MediaTypes.ANIME_EPISODE.value: AnimeEpisode,
}


def _render_history_modal(
    request,
    *,
    source,
    media_type,
    media_id,
    season_number,
    episode_number,
    return_url,
):
    """Render the history modal for a media item.

    For episodes, every Episode row is one play. The creation entry of each
    play is tagged with ``play_id`` so the modal can delete the play itself
    rather than just its audit record, and plays whose history was already
    deleted still get a synthetic entry so they remain removable.
    """
    user_medias = BasicMedia.objects.filter_media(
        request.user,
        media_id,
        media_type,
        source,
        season_number=season_number,
        episode_number=episode_number,
    )
    is_episode = media_type in EPISODE_PLAY_MODELS

    total_medias = user_medias.count()
    timeline_entries = []
    for index, media in enumerate(user_medias, start=1):
        media_entry_number = total_medias - index + 1
        if history := media.history.all():
            entries = history_processor.process_history_entries(
                history,
                media_type,
                media_entry_number,
                request.user,
            )
            if is_episode:
                creation_id = history.last().history_id
                for entry in entries:
                    if entry["id"] == creation_id:
                        entry["play_id"] = media.id
            timeline_entries.extend(entries)
        elif is_episode:
            timeline_entries.append(
                {
                    "id": f"play-{media.id}",
                    "date": media.end_date or media.created_at,
                    "changes": [],
                    "media_entry_number": media_entry_number,
                    "play_id": media.id,
                    "orphan_play": True,
                },
            )
    return render(
        request,
        "app/components/fill_history.html",
        {
            "media_type": media_type,
            "timeline": timeline_entries,
            "total_medias": total_medias,
            "return_url": return_url,
        },
    )


@require_http_methods(["DELETE"])
def delete_episode_play(request, media_type, play_id):
    """Delete a single episode play and re-render the history modal."""
    model = EPISODE_PLAY_MODELS.get(media_type)
    if model is None:
        return HttpResponseBadRequest("Invalid media type")

    try:
        play = model.objects.select_related("item").get(
            id=play_id,
            related_season__user=request.user,
        )
    except model.DoesNotExist:
        return HttpResponse("Play not found", status=404)

    item = play.item
    play.delete()
    logger.info("Deleted %s play %s", media_type, play_id)

    return _render_history_modal(
        request,
        source=item.source,
        media_type=media_type,
        media_id=item.media_id,
        season_number=item.season_number,
        episode_number=item.episode_number,
        return_url=request.GET.get("return_url", ""),
    )


@require_http_methods(["DELETE"])
def delete_history_record(request, media_type, history_id):
    """Delete a specific history record."""
    try:
        historical_model = apps.get_model(
            app_label="app",
            model_name=f"historical{media_type.lower()}",
        )

        historical_model.objects.get(
            history_id=history_id,
            history_user=request.user,
        ).delete()

        logger.info(
            "Deleted history record %s",
            str(history_id),
        )

        # Return empty 200 response - the element will be removed by HTMX
        return HttpResponse()

    except historical_model.DoesNotExist:
        logger.exception(
            "History record %s not found for user %s",
            str(history_id),
            str(request.user),
        )
        return HttpResponse("Record not found", status=404)
