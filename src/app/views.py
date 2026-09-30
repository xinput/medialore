import logging
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import prefetch_related_objects
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from django.utils.timezone import datetime
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from app import config, helpers, history_processor
from app import statistics as stats
from app.forms import AnimeepisodeForm, EpisodeForm, ManualItemForm, get_form_class
from app.models import (
    TV,
    AnimeEpisode,
    AnimeSeason,
    BasicMedia,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
    UserMessage,
)
from app.providers import anime_mappings, manual, services, tmdb, tvdb
from app.templatetags import app_tags
from events.models import NowPlaying
from users.models import (
    DateFormatChoices,
    HomeSortChoices,
    MediaSortChoices,
    MediaStatusChoices,
    User,
)

logger = logging.getLogger(__name__)


NOW_PLAYING_STALE_HOURS = 4

RECENTLY_WATCHED_KEY = "recently_watched"

# In Progress is episode-tracking territory - flat single-watch types
# (Movie, Anime, Game, Book, ...) don't meaningfully sit "in progress" the
# way a season with unwatched episodes does, so only these two show there.
IN_PROGRESS_MEDIA_TYPES = frozenset(
    {MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value},
)

# Games get their own dedicated section/browse page, not a mixed-in slice of
# the dashboard's cross-media-type lists.
DASHBOARD_EXCLUDED_MEDIA_TYPES = frozenset({MediaTypes.GAME.value})

SECTION_DISPLAY = {
    Status.IN_PROGRESS.value: {
        "label": "In Progress",
        "icon": "app/icons/states/in-progress.svg",
        "count_icon": "app/icons/pulse.svg",
        "empty_title": "Nothing is actively moving right now",
        "empty_body": (
            "Start a title and mark it as in progress to see quick updates "
            "and release reminders here."
        ),
        "browse_media_type": MediaTypes.TV.value,
    },
    Status.PLANNING.value: {
        "label": "Planning",
        "icon": "app/icons/states/planning.svg",
        "count_icon": "app/icons/leaf.svg",
        "empty_title": "Your planning shelf is still empty",
        "empty_body": "Add a few titles to planning to see them here.",
        "browse_media_type": MediaTypes.MOVIE.value,
    },
    RECENTLY_WATCHED_KEY: {
        "label": "Recently Watched",
        "icon": "app/icons/history.svg",
        "count_icon": "app/icons/history.svg",
        "empty_title": "Nothing watched yet",
        "empty_body": "Once you mark something as watched, it'll show up here.",
        "browse_media_type": MediaTypes.TV.value,
    },
}


def now_playing(request):
    """Return the live now-playing banner partial for the current user, if any."""
    try:
        playing = request.user.now_playing
    except NowPlaying.DoesNotExist:
        playing = None

    if playing and (timezone.now() - playing.updated_at) > timezone.timedelta(
        hours=NOW_PLAYING_STALE_HOURS,
    ):
        playing.delete()
        playing = None

    return render(request, "app/components/now_playing.html", {"now_playing": playing})


@require_GET
def home(request):
    """Home page with media items in progress and planning."""
    sort_by = request.user.update_preference("home_sort", request.GET.get("sort"))
    status_to_load = request.GET.get("load_status", Status.IN_PROGRESS.value)
    items_limit = 14

    # Every section is one flat cross-media-type list, so a "load more" HTMX
    # request only ever needs a status, never a media_type. Recently
    # Watched isn't handled here - its "load more" lives on its own
    # paginated page (see recently_watched()) since episode-level
    # expansion can make that list run into the thousands.
    if request.headers.get("HX-Request"):
        media_list = BasicMedia.objects.get_home_status_flat(
            user=request.user,
            status=status_to_load,
            sort_by=sort_by,
            items_limit=items_limit,
            load_more=True,
            allowed_media_types=(
                IN_PROGRESS_MEDIA_TYPES
                if status_to_load == Status.IN_PROGRESS.value
                else None
            ),
            excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
        )
        context = {
            "media_list": media_list,
            "home_status": status_to_load,
        }
        return render(request, "app/components/home_grid.html", context)

    home_sections = []
    for key in (Status.IN_PROGRESS.value, Status.PLANNING.value):
        media_list = BasicMedia.objects.get_home_status_flat(
            user=request.user,
            status=key,
            sort_by=sort_by,
            items_limit=items_limit,
            allowed_media_types=(
                IN_PROGRESS_MEDIA_TYPES if key == Status.IN_PROGRESS.value else None
            ),
            excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
        )
        home_sections.append(
            {
                "key": key,
                "id": slugify(key),
                "display": SECTION_DISPLAY[key],
                "media_list": media_list,
                "count": media_list["total"],
                "load_more_url": f"{reverse('home')}?sort={sort_by}&load_status={key}",
            },
        )

    recently_watched_media_list = BasicMedia.objects.get_recently_watched(
        user=request.user,
        items_limit=items_limit,
        excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
    )
    home_sections.append(
        {
            "key": RECENTLY_WATCHED_KEY,
            "id": slugify(RECENTLY_WATCHED_KEY),
            "display": SECTION_DISPLAY[RECENTLY_WATCHED_KEY],
            "media_list": recently_watched_media_list,
            "count": recently_watched_media_list["total"],
            # Episode-level expansion can make this list huge - point to its
            # own page instead of dumping everything into the dashboard.
            "link_to_full_page": True,
        },
    )

    try:
        playing = request.user.now_playing
    except NowPlaying.DoesNotExist:
        playing = None

    context = {
        "home_sections": home_sections,
        "current_sort": sort_by,
        "sort_choices": HomeSortChoices.choices,
        "items_limit": items_limit,
        "now_playing": playing,
    }
    return render(request, "app/home.html", context)


RECENTLY_WATCHED_PAGE_SIZE = 20


@require_GET
def recently_watched(request):
    """Dedicated page listing every Recently Watched item.

    Split out from the dashboard because episode-level expansion (one card
    per watched episode, not per season) can make this list huge. Paged in
    fixed 20-item batches via "Load more" - fetching and rendering
    thousands of items in one shot was the whole problem this page fixes.
    """
    if request.headers.get("HX-Request"):
        offset = int(request.GET.get("offset", 0))
        media_list = BasicMedia.objects.get_recently_watched(
            user=request.user,
            items_limit=RECENTLY_WATCHED_PAGE_SIZE,
            offset=offset,
            excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
        )
        next_offset = offset + RECENTLY_WATCHED_PAGE_SIZE
        section_id = slugify(RECENTLY_WATCHED_KEY)
        context = {
            "media_list": media_list,
            "home_status": RECENTLY_WATCHED_KEY,
            "section_id": section_id,
            "next_offset": next_offset,
            "has_more": next_offset < media_list["total"],
        }
        return render(
            request,
            "app/components/recently_watched_load_more.html",
            context,
        )

    media_list = BasicMedia.objects.get_recently_watched(
        user=request.user,
        items_limit=RECENTLY_WATCHED_PAGE_SIZE,
        excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
    )
    section = {
        "key": RECENTLY_WATCHED_KEY,
        "id": slugify(RECENTLY_WATCHED_KEY),
        "display": SECTION_DISPLAY[RECENTLY_WATCHED_KEY],
        "media_list": media_list,
        "count": media_list["total"],
        "paginated_load_more": True,
        "load_more_url": (
            f"{reverse('recently_watched')}?offset={RECENTLY_WATCHED_PAGE_SIZE}"
        ),
    }
    context = {
        "section": section,
        "items_limit": RECENTLY_WATCHED_PAGE_SIZE,
    }
    return render(request, "app/recently_watched.html", context)


@require_POST
def progress_edit(request, media_type, instance_id):
    """Increase or decrease the progress of a media item from home page."""
    operation = request.POST["operation"]

    media = helpers.get_owned_media_or_404(
        request, media_type, instance_id, prefetch=True
    )

    if operation == "increase":
        media.increase_progress()
    elif operation == "decrease":
        media.decrease_progress()

    if media_type in (MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value):
        # clear prefetch cache to get the updated episodes
        media.refresh_from_db()
        prefetch_related_objects([media], "episodes")

    context = {
        "media": media,
    }
    return render(
        request,
        "app/components/progress_changer.html",
        context,
    )


def _build_media_list_section(request, target_user, media_type):
    """Build the paginated, filtered list context for one media type."""
    if request.user == target_user:
        layout = target_user.update_preference(
            f"{media_type}_layout",
            request.GET.get("layout"),
        )
        sort_filter = target_user.update_preference(
            f"{media_type}_sort",
            request.GET.get("sort"),
        )
        status_filter = target_user.update_preference(
            f"{media_type}_status",
            request.GET.get("status"),
        )
    else:
        layout = target_user.get_valid_preference(
            f"{media_type}_layout",
            request.GET.get("layout"),
        )
        sort_filter = target_user.get_valid_preference(
            f"{media_type}_sort",
            request.GET.get("sort"),
        )
        status_filter = target_user.get_valid_preference(
            f"{media_type}_status",
            request.GET.get("status"),
        )

    search_query = request.GET.get("search", "")
    page = request.GET.get("page", 1)

    # Prepare status filter for database query
    if not status_filter:
        status_filter = MediaStatusChoices.ALL

    # Get media list with filters applied
    media_queryset = BasicMedia.objects.get_media_list(
        user=target_user,
        media_type=media_type,
        status_filter=status_filter,
        sort_filter=sort_filter,
        search=search_query,
    )

    # Paginate results
    items_per_page = 32
    paginator = Paginator(media_queryset, items_per_page)
    media_page = paginator.get_page(page)

    BasicMedia.objects.annotate_max_progress(
        media_page.object_list,
        media_type,
    )

    return {
        "media_type": media_type,
        "media_type_plural": app_tags.media_type_readable_plural(media_type).lower(),
        "media_list": media_page,
        "current_layout": layout,
        "layout_class": (
            f"#media-grid-{media_type}"
            if layout == "grid"
            else f"#table-body-{media_type}"
        ),
        "current_sort": sort_filter,
        "current_status": status_filter,
        "sort_choices": MediaSortChoices.choices,
        "status_choices": MediaStatusChoices.choices,
        "target_user": target_user,
    }


@login_not_required
@require_GET
def media_list(request, username, media_type):  # noqa: C901, PLR0912 redirect + visibility checks + merge branch
    """Return the media list page."""
    target_user = get_object_or_404(User, username=username)
    is_full_page_request = not request.headers.get("HX-Request")

    if is_full_page_request:
        merged_type = helpers.merged_anime_media_type(media_type)
        if merged_type != media_type:
            return redirect(
                "medialist",
                username=target_user.username,
                media_type=merged_type,
            )

    if request.user != target_user:
        # privacy check then media type check
        if target_user.profile_private:
            msg = "User not found"
            raise Http404(msg)

        enabled_media_types = target_user.get_enabled_media_types()
        if not enabled_media_types:
            msg = "User doesn't have any media types enabled"
            raise Http404(msg)

        is_anime_via_animeseries = (
            media_type == MediaTypes.ANIME.value
            and MediaTypes.ANIME_SERIES.value in enabled_media_types
        )
        if media_type not in enabled_media_types and not is_anime_via_animeseries:
            return redirect(
                "medialist",
                username=target_user.username,
                media_type=enabled_media_types[0],
            )

    if is_full_page_request and media_type == MediaTypes.ANIME.value:
        merged_context = {
            "media_type": MediaTypes.ANIME.value,
            "target_user": target_user,
        }
        if target_user.anime_enabled:
            merged_context["anime_section"] = _build_media_list_section(
                request,
                target_user,
                MediaTypes.ANIME.value,
            )
        if target_user.animeseries_enabled:
            merged_context["animeseries_section"] = _build_media_list_section(
                request,
                target_user,
                MediaTypes.ANIME_SERIES.value,
            )
        return render(request, "app/media_list_merged.html", merged_context)

    context = _build_media_list_section(request, target_user, media_type)

    # Handle HTMX requests for partial updates
    if request.headers.get("HX-Request"):
        # Filtering from empty list
        if request.headers.get("HX-Target") == f"empty_list_{media_type}":
            # If still empty, keep user in the same page
            if not context["media_list"].object_list:
                return HttpResponse(status=204)
            response = HttpResponse()
            response["HX-Redirect"] = reverse(
                "medialist", args=[target_user.username, media_type]
            )
            return response
        if context["current_layout"] == "grid":
            template_name = "app/components/media_grid_items.html"
        else:
            template_name = "app/components/media_table_items.html"
    else:
        template_name = "app/media_list.html"

    return render(request, template_name, context)


@require_GET
def media_search(request):
    """Return the media search page."""
    media_type = request.user.update_preference(
        "last_search_type",
        request.GET["media_type"],
    )
    query = request.GET["q"]
    page = int(request.GET.get("page", 1))
    layout = request.GET.get("layout", "grid")

    # only receives source when searching with secondary source
    source = request.GET.get(
        "source",
        config.get_default_source_name(media_type).value,
    )

    data = services.search(media_type, query, page, source)

    # Enrich search results with user tracking data
    if data.get("results"):
        data["results"] = helpers.enrich_items_with_user_data(
            request, data["results"], "search"
        )

    context = {
        "data": data,
        "source": source,
        "media_type": media_type,
        "layout": layout,
    }

    return render(request, "app/search.html", context)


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
def media_details(request, source, media_type, media_id, title):  # noqa: ARG001 title for URL
    """Return the details page for a media item."""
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

    context = {
        "media": media_metadata,
        "media_type": media_type,
        "user_medias": user_medias,
        "current_instance": current_instance,
        "watch_providers": watch_providers,
        "watch_provider_region": request.user.watch_provider_region,
    }
    return render(request, "app/media_details.html", context)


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

    cache_key = f"{source}_{media_type}_{media_id}"
    if media_type in (MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value):
        cache_key += f"_{season_number}"

    ttl = cache.ttl(cache_key)
    logger.debug("%s - Cache TTL for: %s", cache_key, ttl)

    if ttl is not None and ttl > (settings.CACHE_TIMEOUT - 3):
        msg = "The data was recently synced, please wait a few seconds."
        messages.error(request, msg)
        logger.error(msg)
    else:
        deleted = cache.delete(cache_key)
        logger.debug("%s - Old cache deleted: %s", cache_key, deleted)

        metadata = services.get_media_metadata(
            media_type,
            media_id,
            source,
            [season_number],
        )
        item, _ = Item.objects.update_or_create(
            media_id=media_id,
            source=source,
            media_type=media_type,
            season_number=season_number,
            defaults={
                "title": metadata["title"],
                "title_en": metadata.get("title_en", ""),
                "image": metadata["image"],
            },
        )
        title = metadata["title"]
        if season_number:
            title += f" - Season {season_number}"

        if media_type in (MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value):
            is_anime = media_type == MediaTypes.ANIME_SEASON.value
            process_episodes = (
                tvdb.process_episodes if is_anime else tmdb.process_episodes
            )
            episode_media_type = (
                MediaTypes.ANIME_EPISODE.value if is_anime else MediaTypes.EPISODE.value
            )
            metadata["episodes"] = process_episodes(
                metadata,
                [],
            )

            # Create a dictionary of existing episodes keyed by episode number
            existing_episodes = {
                ep.episode_number: ep
                for ep in Item.objects.filter(
                    source=source,
                    media_type=episode_media_type,
                    media_id=media_id,
                    season_number=season_number,
                )
            }

            episodes_to_update = []
            episode_count = 0

            for episode_data in metadata["episodes"]:
                episode_number = episode_data["episode_number"]
                if episode_number in existing_episodes:
                    episode_item = existing_episodes[episode_number]
                    episode_item.title = metadata["title"]
                    episode_item.image = episode_data["image"]
                    episodes_to_update.append(episode_item)
                    episode_count += 1

            logger.info(
                "Found %s existing episodes to update for %s",
                episode_count,
                title,
            )

            if episodes_to_update:
                updated_count = Item.objects.bulk_update(
                    episodes_to_update,
                    ["title", "image"],
                    batch_size=100,
                )
                logger.info(
                    "Successfully updated %s episodes for %s",
                    updated_count,
                    title,
                )

        item.fetch_releases(delay=False)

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


def _reclassify_anime_movie(media_type, media_id, source, user):
    """Detect a fresh TMDB Movie track that's actually anime.

    Manually tracking a TMDB search result never went through the
    anime-mapping check webhooks/imports already do at write time (see
    MovieWebhookMixin._process_movie), so a movie without a MAL mapping yet
    at add-time stayed miscategorized as Movie until the next manual
    `migrate_anime_movies --apply` run. Only called for a fresh track (an
    existing Movie row is left alone - that's what the migrate command is
    for).
    """
    if (
        media_type != MediaTypes.MOVIE.value
        or source != Sources.TMDB.value
        or not user.anime_enabled
    ):
        return media_type

    mapping_data = anime_mappings.fetch_mapping_data()
    mal_id, _ = anime_mappings.get_mal_id_from_tmdb_movie(mapping_data, media_id)
    return MediaTypes.ANIME.value if mal_id else media_type


@require_GET
def track_modal(
    request,
    source,
    media_type,
    media_id,
    season_number=None,
):
    """Return the tracking form for a media item."""
    instance_id = request.GET.get("instance_id")
    if instance_id:
        media = BasicMedia.objects.get_media(
            request.user,
            media_type,
            instance_id,
        )
    elif request.GET.get("is_create"):
        media = None
    else:
        # no specific instance, try to find the first one
        user_medias = BasicMedia.objects.filter_media(
            request.user,
            media_id,
            media_type,
            source,
            season_number=season_number,
        )
        media = user_medias.first()
        if media:
            instance_id = media.id

    if media is None:
        media_type = _reclassify_anime_movie(media_type, media_id, source, request.user)

    initial_data = {
        "media_id": media_id,
        "source": source,
        "media_type": media_type,
        "season_number": season_number,
        "instance_id": instance_id,
    }

    release_date = None
    if media:
        title = media.item
        if media_type == MediaTypes.GAME.value:
            initial_data["progress"] = helpers.minutes_to_hhmm(media.progress)
    else:
        metadata = services.get_media_metadata(
            media_type,
            media_id,
            source,
            [season_number],
        )
        title = metadata["title"]
        if media_type == MediaTypes.SEASON.value:
            title += f" S{season_number}"

        # Movie/Anime/Game are the only types with a single user-facing
        # end_date field (TV/Season and their anime equivalents compute
        # dates from episodes), so they're the only ones that can offer a
        # "use release date" shortcut.
        if media_type in {
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.GAME.value,
        }:
            release_date = metadata.get("details", {}).get("release_date")

    form = get_form_class(media_type)(instance=media, initial=initial_data)

    return render(
        request,
        "app/components/fill_track.html",
        {
            "title": title,
            "form": form,
            "release_date": release_date,
            "media": media,
            "return_url": request.GET["return_url"],
        },
    )


@require_POST
def media_save(request):
    """Save or update media data to the database."""
    media_id = request.POST["media_id"]
    source = request.POST["source"]
    media_type = request.POST["media_type"]
    season_number = request.POST.get("season_number")
    instance_id = request.POST.get("instance_id")

    if instance_id:
        instance = helpers.get_owned_media_or_404(request, media_type, instance_id)
    else:
        metadata = services.get_media_metadata(
            media_type,
            media_id,
            source,
            [season_number],
        )
        item, _ = Item.objects.update_or_create(
            media_id=media_id,
            source=source,
            media_type=media_type,
            season_number=season_number,
            defaults={
                "title": metadata["title"],
                "title_en": metadata.get("title_en", ""),
                "image": metadata["image"],
            },
        )
        model = apps.get_model(app_label="app", model_name=media_type)
        instance = model(item=item, user=request.user)

    # Validate the form and save the instance if it's valid
    form_class = get_form_class(media_type)
    form = form_class(request.POST, instance=instance)
    if form.is_valid():
        form.save()
        logger.info("%s saved successfully.", form.instance)
    else:
        logger.error(form.errors.as_json())
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(
                    request,
                    f"{field.replace('_', ' ').title()}: {error}",
                )

    return helpers.redirect_back(request)


@require_POST
def media_delete(request):
    """Delete media data from the database."""
    instance_id = request.POST["instance_id"]
    media_type = request.POST["media_type"]
    media = helpers.get_owned_media_or_404(request, media_type, instance_id)
    media.delete()
    logger.info("%s deleted successfully.", media)

    return helpers.redirect_back(request)


@require_POST
def mark_user_messages_shown(request):
    """Mark all unseen persistent messages for the user as shown."""
    message_ids = [
        int(message_id)
        for message_id in request.POST.getlist("message_ids")
        if message_id.isdigit()
    ]
    if not message_ids:
        return HttpResponse(status=204)

    UserMessage.objects.filter(
        id__in=message_ids,
        user=request.user,
        shown_at__isnull=True,
    ).update(shown_at=timezone.now())
    return HttpResponse(status=204)


@require_POST
def episode_save(request):
    """Handle the creation, deletion, and updating of episodes for a season."""
    media_id = request.POST["media_id"]
    season_number = int(request.POST["season_number"])
    episode_number = int(request.POST["episode_number"])
    source = request.POST["source"]
    media_type = request.POST["media_type"]

    is_anime = media_type in (
        MediaTypes.ANIME_SEASON.value,
        MediaTypes.ANIME_EPISODE.value,
    )
    form_class = AnimeepisodeForm if is_anime else EpisodeForm
    season_model = AnimeSeason if is_anime else Season

    form = form_class(request.POST)
    if not form.is_valid():
        logger.error("Form validation failed: %s", form.errors)
        return HttpResponseBadRequest("Invalid form data")

    try:
        related_season = season_model.objects.get(
            item__media_id=media_id,
            item__source=source,
            item__season_number=season_number,
            item__episode_number=None,
            user=request.user,
        )
    except season_model.DoesNotExist:
        series_metadata = services.get_media_metadata(
            "anime_series_with_seasons" if is_anime else "tv_with_seasons",
            media_id,
            source,
            [season_number],
        )
        season_metadata = series_metadata[f"season/{season_number}"]
        show_title = season_metadata["title"] if is_anime else series_metadata["title"]
        show_title_en = "" if is_anime else series_metadata.get("title_en", "")

        item, _ = Item.objects.update_or_create(
            media_id=media_id,
            source=Sources.TVDB.value if is_anime else Sources.TMDB.value,
            media_type=(
                MediaTypes.ANIME_SEASON.value if is_anime else MediaTypes.SEASON.value
            ),
            season_number=season_number,
            defaults={
                "title": show_title,
                "title_en": show_title_en,
                "image": season_metadata["image"],
            },
        )
        related_season = season_model.objects.create(
            item=item,
            user=request.user,
            score=None,
            status=Status.IN_PROGRESS.value,
            notes="",
        )

        logger.info("%s did not exist, it was created successfully.", related_season)

    related_season.watch(episode_number, form.cleaned_data["end_date"])

    return helpers.redirect_back(request)


@require_http_methods(["GET", "POST"])
def create_entry(request):
    """Return the form for manually adding media items."""
    if request.method == "GET":
        # TVDB-backed anime types have no manual-creation form support yet
        # (no parent-series field handling, no add flow at all in this phase).
        no_manual_creation_yet = {
            MediaTypes.ANIME_SERIES.value,
            MediaTypes.ANIME_SEASON.value,
            MediaTypes.ANIME_EPISODE.value,
        }
        media_types = [
            mt
            for mt in MediaTypes.values
            if mt not in no_manual_creation_yet and helpers.model_exists("app", mt)
        ]
        return render(request, "app/create_entry.html", {"media_types": media_types})

    # Process the form submission
    form = ManualItemForm(request.POST, user=request.user)
    if not form.is_valid():
        # Handle form validation errors
        logger.error(form.errors.as_json())
        helpers.form_error_messages(form, request)
        return redirect("create_entry")

    # Try to save the item
    try:
        item = form.save()
    except IntegrityError:
        # Handle duplicate item
        media_name = form.cleaned_data["title"]
        if form.cleaned_data.get("season_number"):
            media_name += f" - Season {form.cleaned_data['season_number']}"
        if form.cleaned_data.get("episode_number"):
            media_name += f" - Episode {form.cleaned_data['episode_number']}"

        logger.exception("%s already exists in the database.", media_name)
        messages.error(request, f"{media_name} already exists in the database.")
        return redirect("create_entry")

    # Prepare and validate the media form
    updated_request = request.POST.copy()
    updated_request.update({"source": item.source, "media_id": item.media_id})
    media_form = get_form_class(item.media_type)(updated_request)

    if not media_form.is_valid():
        # Handle media form validation errors
        logger.error(media_form.errors.as_json())
        helpers.form_error_messages(media_form, request)

        # Delete the item since the media creation failed
        item.delete()
        logger.info("%s was deleted due to media form validation failure", item)
        return redirect("create_entry")

    # Save the media instance
    media_form.instance.user = request.user
    media_form.instance.item = item

    # Handle relationships based on media type
    if item.media_type == MediaTypes.SEASON.value:
        media_form.instance.related_tv = form.cleaned_data["parent_tv"]
    elif item.media_type == MediaTypes.EPISODE.value:
        media_form.instance.related_season = form.cleaned_data["parent_season"]

    media_form.save()

    # Success message
    msg = f"{item} added successfully."
    messages.success(request, msg)
    logger.info(msg)

    return redirect("create_entry")


@require_GET
def search_parent_tv(request):
    """Return the search results for parent TV shows."""
    query = request.GET.get("q", "").strip()

    if len(query) <= 1:
        return render(request, "app/components/search_parent_tv.html")

    logger.debug(
        "%s - Searching for TV shows with query: %s",
        request.user.username,
        query,
    )

    parent_tvs = TV.objects.filter(
        user=request.user,
        item__source=Sources.MANUAL.value,
        item__media_type=MediaTypes.TV.value,
        item__title__icontains=query,
    )[:5]

    return render(
        request,
        "app/components/search_parent_tv.html",
        {"results": parent_tvs, "query": query},
    )


@require_GET
def search_parent_season(request):
    """Return the search results for parent seasons."""
    query = request.GET.get("q", "").strip()

    if len(query) <= 1:
        return render(request, "app/components/search_parent_tv.html")

    logger.debug(
        "%s - Searching for seasons with query: %s",
        request.user.username,
        query,
    )

    parent_seasons = Season.objects.filter(
        user=request.user,
        item__source=Sources.MANUAL.value,
        item__media_type=MediaTypes.SEASON.value,
        item__title__icontains=query,
    )[:5]

    return render(
        request,
        "app/components/search_parent_season.html",
        {"results": parent_seasons, "query": query},
    )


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


@require_GET
def statistics(request):
    """Return the statistics page."""
    # Set default date range to last year
    timeformat = "%Y-%m-%d"
    today = timezone.localdate()
    one_year_ago = today.replace(year=today.year - 1)

    # Get date parameters with defaults
    start_date_str = request.GET.get("start-date") or one_year_ago.strftime(timeformat)
    end_date_str = request.GET.get("end-date") or today.strftime(timeformat)

    if start_date_str == "all" and end_date_str == "all":
        start_date = None
        end_date = None
    else:
        start_date = parse_date(start_date_str)
        end_date = parse_date(end_date_str)

        if start_date and end_date:
            # Convert to datetime with timezone awareness
            start_date = timezone.make_aware(
                datetime.combine(start_date, datetime.min.time()),
            )

            # End date should be end of day
            end_date = timezone.make_aware(
                datetime.combine(end_date, datetime.max.time()),
            )

    # Get all user media data in a single operation
    user_media, media_count = stats.get_user_media(
        request.user,
        start_date,
        end_date,
    )

    # Calculate all statistics from the retrieved data
    media_type_distribution = stats.get_media_type_distribution(
        media_count,
    )
    score_distribution, top_rated = stats.get_score_distribution(user_media)
    status_distribution = stats.get_status_distribution(user_media)
    status_pie_chart_data = stats.get_status_pie_chart_data(
        status_distribution,
    )
    timeline = stats.get_timeline(user_media)

    activity_data = stats.get_activity_data(request.user, start_date, end_date)

    context = {
        "start_date": start_date,
        "end_date": end_date,
        "media_count": media_count,
        "activity_data": activity_data,
        "media_type_distribution": media_type_distribution,
        "score_distribution": score_distribution,
        "top_rated": top_rated,
        "status_distribution": status_distribution,
        "status_pie_chart_data": status_pie_chart_data,
        "timeline": timeline,
        "date_format_values": DateFormatChoices.values,
    }

    return render(request, "app/statistics.html", context)


@login_not_required
@require_GET
def service_worker(_request):
    """Serve the service worker file."""
    sw_path = Path(settings.STATICFILES_DIRS[0]) / "js" / "serviceworker.js"
    with sw_path.open() as f:
        response = HttpResponse(f.read(), content_type="application/javascript")
        response["Service-Worker-Allowed"] = "/"
        return response


@login_not_required
@require_GET
def service_worker_kill_switch(_request):
    """Unregister stale /sw.js service workers from a previous deployment."""
    script = (
        "self.addEventListener('install', () => self.skipWaiting());\n"
        "self.addEventListener('activate', () => {\n"
        "  self.registration.unregister()\n"
        "    .then(() => self.clients.matchAll())\n"
        "    .then((clients) => {\n"
        "      clients.forEach((client) => client.navigate(client.url));\n"
        "    });\n"
        "});\n"
    )
    return HttpResponse(script, content_type="application/javascript")


@login_not_required
@require_GET
def workbox_stub(_request):
    """No-op stub for stale workbox-*.js requests from a previous deployment."""
    return HttpResponse("", content_type="application/javascript")
