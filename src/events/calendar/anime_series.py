import logging

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from simple_history.utils import bulk_create_with_history

from app.models import AnimeSeason, AnimeSeries, Item, MediaTypes, Status
from app.providers import services, tvdb
from events.models import Event

from .tv import get_episode_datetime, get_tvmaze_episode_map

logger = logging.getLogger(__name__)


def process_anime_series(series_item, events_bulk):
    """Process an anime series and create events for all its seasons and episodes."""
    logger.info("Processing anime series: %s", series_item)

    try:
        series_data = tvdb.series(series_item.media_id)
        if not series_data or not series_data["related"]["seasons"]:
            logger.warning("No seasons found for anime series: %s", series_item)
            return

        season_numbers = [
            season["season_number"] for season in series_data["related"]["seasons"]
        ]
        seasons_data = tvdb.series_with_seasons(series_item.media_id, season_numbers)
        tvmaze_map = get_tvmaze_episode_map(series_item.media_id)

        processed_season_items = []
        for season_number in season_numbers:
            season_metadata = seasons_data.get(f"season/{season_number}")
            if season_metadata:
                season_item = process_anime_season_episodes(
                    series_item,
                    season_metadata,
                    events_bulk,
                    tvmaze_map,
                )
                if season_item:
                    processed_season_items.append(season_item)

        reopen_completed_anime_with_new_seasons(
            series_item,
            processed_season_items,
            events_bulk,
        )

    except services.ProviderAPIError:
        logger.warning("Failed to fetch metadata for %s", series_item)
    except Exception:
        logger.exception("Error processing %s", series_item)


def process_anime_season_episodes(
    series_item,
    season_metadata,
    events_bulk,
    tvmaze_map,
):
    """Create/reuse the season item and add events for each of its episodes."""
    if not season_metadata.get("episodes"):
        logger.warning(
            "%s - No episodes found for season %s",
            series_item,
            season_metadata["season_number"],
        )
        return None

    season_item, _ = Item.objects.get_or_create(
        media_id=series_item.media_id,
        source=series_item.source,
        media_type=MediaTypes.ANIME_SEASON.value,
        season_number=season_metadata["season_number"],
        defaults={
            "title": series_item.title,
            "image": season_metadata.get("image", ""),
        },
    )

    for episode in season_metadata["episodes"]:
        episode_number = episode["episode_number"]
        season_number = season_metadata["season_number"]

        episode_datetime = get_episode_datetime(
            episode,
            season_number,
            episode_number,
            tvmaze_map,
        )

        events_bulk.append(
            Event(
                item=season_item,
                content_number=episode_number,
                datetime=episode_datetime,
            ),
        )

    return season_item


def reopen_completed_anime_with_new_seasons(series_item, season_items, events_bulk):
    """Create planning seasons for completed anime entries when a new season airs soon.

    Status is left untouched - an unreleased Planning season never blocks the
    rollup from staying Completed, so there's nothing to flip.
    """
    eligible_season_items = [
        season_item
        for season_item in season_items
        if season_item.season_number and season_item.season_number > 0
    ]
    season_item_map = {
        season_item.season_number: season_item for season_item in eligible_season_items
    }
    if not season_item_map:
        logger.info(
            "%s - No processed seasons eligible for completed-anime reopening",
            series_item,
        )
        return

    # Only future season events should reopen a completed series; processed
    # past-only seasons can exist when local season tracking was incomplete.
    future_season_numbers = {
        event.item.season_number
        for event in events_bulk
        if event.item in eligible_season_items and event.datetime >= timezone.now()
    }
    if not future_season_numbers:
        logger.info(
            "%s - Processed seasons have no future events; "
            "skipping completed-anime reopening",
            series_item,
        )
        return

    sorted_season_numbers = sorted(future_season_numbers)
    completed_series = list(
        AnimeSeries.objects.filter(
            item=series_item,
            status=Status.COMPLETED.value,
        )
        .select_related("user")
        .prefetch_related(
            Prefetch(
                "anime_seasons",
                queryset=AnimeSeason.objects.select_related("item"),
            ),
        ),
    )
    if not completed_series:
        logger.info("%s - No completed anime entries to reopen", series_item)
        return

    logger.info(
        "%s - Checking %d completed anime entries against discovered seasons %s",
        series_item,
        len(completed_series),
        sorted_season_numbers,
    )

    seasons_by_series_id = {}
    series_needing_new_seasons = []

    for series in completed_series:
        existing_season_numbers = {
            season.item.season_number
            for season in series.anime_seasons.all()
            if season.item.season_number and season.item.season_number > 0
        }
        missing_season_numbers = [
            season_number
            for season_number in sorted_season_numbers
            if season_number not in existing_season_numbers
        ]

        if not missing_season_numbers:
            logger.info(
                "%s - User %s already tracks all discovered seasons",
                series_item,
                series.user,
            )
            continue

        logger.info(
            "%s - Reopening completed anime for user %s; new seasons: %s",
            series_item,
            series.user,
            missing_season_numbers,
        )
        seasons_by_series_id[series.id] = [
            AnimeSeason(
                item=season_item_map[season_number],
                related_series=series,
                user=series.user,
                status=Status.PLANNING.value,
            )
            for season_number in missing_season_numbers
        ]
        series_needing_new_seasons.append(series)

    if not seasons_by_series_id:
        logger.info("%s - No completed anime entries required reopening", series_item)
        return

    with transaction.atomic():
        for series in series_needing_new_seasons:
            bulk_create_with_history(
                seasons_by_series_id[series.id],
                AnimeSeason,
                default_user=series.user,
            )
            logger.info(
                "%s - Reopened anime for user %s and created %d planning seasons",
                series_item,
                series.user,
                len(seasons_by_series_id[series.id]),
            )
