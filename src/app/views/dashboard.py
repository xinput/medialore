"""Home page: Now Playing, In Progress, Planning and Recently Watched."""

from django.db.models import prefetch_related_objects
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_POST

from app import helpers
from app.concerts import display as concert_display
from app.models import (
    SEASON_MEDIA_TYPES,
    BasicMedia,
    Concert,
    MediaTypes,
    Status,
    UserMessage,
)
from app.models.queries import RecentlyWatchedEpisodeEntry
from app.providers import services
from events.models import NowPlaying
from users.models import (
    HomeSortChoices,
)

NOW_PLAYING_STALE_HOURS = 4


RECENTLY_WATCHED_KEY = "recently_watched"


# In Progress is episode-tracking territory - flat single-watch types
# (Movie, Anime, Game, Book, ...) don't meaningfully sit "in progress" the
# way a season with unwatched episodes does, so only these two show there.
IN_PROGRESS_MEDIA_TYPES = SEASON_MEDIA_TYPES


# Games get their own dedicated section/browse page, not a mixed-in slice of
# the dashboard's cross-media-type lists.
DASHBOARD_EXCLUDED_MEDIA_TYPES = frozenset({MediaTypes.GAME.value})
# Concerts get their own "Upcoming concerts" rail instead of the status sections.
HOME_STATUS_EXCLUDED_MEDIA_TYPES = DASHBOARD_EXCLUDED_MEDIA_TYPES | {
    MediaTypes.CONCERT.value
}
UPCOMING_CONCERTS_KEY = "upcoming_concerts"


# Default order of the home sections; users can change it in Preferences
HOME_SECTION_ORDER = (
    Status.IN_PROGRESS.value,
    UPCOMING_CONCERTS_KEY,
    RECENTLY_WATCHED_KEY,
    Status.PLANNING.value,
)


def home_section_order(user):
    """Return every home section key in the user's order.

    Saved keys come first; sections the user never placed (new ones, or
    sections added after the order was saved) follow in the default order.
    """
    saved = [key for key in user.home_section_order or [] if key in HOME_SECTION_ORDER]
    saved = list(dict.fromkeys(saved))
    return saved + [key for key in HOME_SECTION_ORDER if key not in saved]


def home_section_choices(user):
    """Return [(key, label)] of the home sections in the user's order."""
    return [(key, SECTION_DISPLAY[key]["label"]) for key in home_section_order(user)]


SECTION_DISPLAY = {
    Status.IN_PROGRESS.value: {
        "label": "Continue",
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
    UPCOMING_CONCERTS_KEY: {
        "label": "Upcoming concerts",
        "icon": "app/icons/calendar.svg",
        "count_icon": "app/icons/calendar.svg",
        "empty_title": "",
        "empty_body": "",
        "browse_media_type": MediaTypes.CONCERT.value,
    },
    RECENTLY_WATCHED_KEY: {
        "label": "Recently watched",
        "icon": "app/icons/history.svg",
        "count_icon": "app/icons/history.svg",
        "empty_title": "Nothing watched yet",
        "empty_body": "Once you mark something as watched, it'll show up here.",
        "browse_media_type": MediaTypes.TV.value,
    },
}


def _current_now_playing(user):
    """Return the user's banner row, deleting it first if it went stale."""
    try:
        playing = user.now_playing
    except NowPlaying.DoesNotExist:
        return None

    if (timezone.now() - playing.updated_at) > timezone.timedelta(
        hours=NOW_PLAYING_STALE_HOURS,
    ):
        playing.delete()
        return None
    return playing


def now_playing(request):
    """Return the live now-playing banner partial for the current user, if any."""
    playing = _current_now_playing(request.user)
    return render(request, "app/components/now_playing.html", {"now_playing": playing})


# Home renders from cached provider metadata only: after the 24-hour cache
# expires, fetching episode names for every card made the first page load
# take several seconds. Cards with missing names load them afterwards from
# episode_label().
@require_GET
@services.cache_only()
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
            excluded_media_types=HOME_STATUS_EXCLUDED_MEDIA_TYPES,
        )
        context = {
            "media_list": media_list,
            "home_status": status_to_load,
            # Home shows Planning as a horizontal rail; appended cards need
            # the same fixed widths
            "rail": status_to_load == Status.PLANNING.value,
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
            excluded_media_types=HOME_STATUS_EXCLUDED_MEDIA_TYPES,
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

    playing = _current_now_playing(request.user)

    concerts = concert_display.upcoming_concerts(request.user, items_limit)
    if concerts["total"]:
        home_sections.append(
            {
                "key": UPCOMING_CONCERTS_KEY,
                "id": slugify(UPCOMING_CONCERTS_KEY),
                "display": SECTION_DISPLAY[UPCOMING_CONCERTS_KEY],
                "media_list": concerts,
                "count": concerts["total"],
                "link_to_full_page": True,
                "full_page_url": reverse(
                    "medialist", args=[request.user.username, MediaTypes.CONCERT.value]
                ),
            },
        )

    order = home_section_order(request.user)
    home_sections.sort(key=lambda section: order.index(section["key"]))

    counts = {section["key"]: section["count"] for section in home_sections}
    context = {
        "home_sections": home_sections,
        "in_progress_count": counts.get(Status.IN_PROGRESS.value, 0),
        "planning_count": counts.get(Status.PLANNING.value, 0),
        "current_sort": sort_by,
        "sort_choices": HomeSortChoices.choices,
        "items_limit": items_limit,
        "now_playing": playing,
        "concerts_to_confirm": concert_display.concerts_to_confirm(request.user),
        # Concerts live outside the Planning section but still count as planned
        "planned_concerts": Concert.objects.filter(
            user=request.user, status=Status.PLANNING.value
        ).count(),
    }
    return render(request, "app/home.html", context)


RECENTLY_WATCHED_PAGE_SIZE = 20


@require_GET
@services.cache_only()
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


@require_GET
def episode_label(request, media_type, instance_id):
    """Render an episode label that Home skipped because it was not cached.

    Without an ``episode`` query it is the next episode of a Continue card,
    with one it is the watched episode of a Recently watched card.
    """
    if media_type not in SEASON_MEDIA_TYPES:
        raise Http404
    media = helpers.get_owned_media_or_404(
        request, media_type, instance_id, prefetch=True
    )
    episode_id = request.GET.get("episode")
    if episode_id is None:
        return render(
            request,
            "app/components/next_episode_label.html",
            {"media": media},
        )

    episode = next(
        (episode for episode in media.episodes.all() if str(episode.id) == episode_id),
        None,
    )
    if episode is None:
        raise Http404
    return render(
        request,
        "app/components/recent_episode_link.html",
        {"media": RecentlyWatchedEpisodeEntry(media, episode)},
    )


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

    if media_type in SEASON_MEDIA_TYPES:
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
