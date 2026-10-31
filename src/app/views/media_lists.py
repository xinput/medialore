"""Per-user media list pages and search."""

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from app import config, helpers
from app.concerts import geo
from app.concerts import search as concert_search
from app.models import (
    BasicMedia,
    MediaTypes,
)
from app.providers import services
from app.templatetags import app_tags
from users.models import (
    MediaSortChoices,
    MediaStatusChoices,
    User,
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


@require_GET
def my_media_list(request, media_type):
    """Redirect to the signed-in user's list, for links that know no username.

    The installed app's manifest shortcuts use this route, since a manifest
    is static and cannot contain the username.
    """
    return redirect("medialist", username=request.user.username, media_type=media_type)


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
    # The search tab opens this page without a query or type: show the
    # search field, preset to the last type searched.
    media_type = request.GET.get("media_type") or app_tags.normalize_anime_search_type(
        request.user.last_search_type,
        request.user,
    )
    if media_type == MediaTypes.CONCERT.value and settings.CONCERTS_RETIRED:
        media_type = app_tags.normalize_anime_search_type(media_type, request.user)
    media_type = request.user.update_preference("last_search_type", media_type)
    query = request.GET.get("q", "").strip()
    page = int(request.GET.get("page", 1))
    layout = request.GET.get("layout", "grid")
    search_types = app_tags.get_search_media_types(request.user)

    if not query:
        return render(
            request,
            "app/search.html",
            {
                "data": {},
                "query": query,
                "media_type": media_type,
                "layout": layout,
                "search_types": search_types,
            },
        )

    if media_type == MediaTypes.CONCERT.value:
        return _concert_search(request, query, layout, search_types)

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
        "query": query,
        "source": source,
        "media_type": media_type,
        "layout": layout,
        "search_types": search_types,
    }

    return render(request, "app/search.html", context)


def _page_param(request, name):
    try:
        return max(int(request.GET.get(name, 1)), 1)
    except ValueError:
        return 1


def _concert_search(request, query, layout, search_types):
    """Render concert search: upcoming from Eventim, past from setlist.fm."""
    try:
        year = int(request.GET["year"]) if request.GET.get("year") else None
    except ValueError:
        year = None
    city = request.GET.get("city", "").strip() or None
    home_area = geo.user_area(request.user)
    nearby = home_area is not None and request.GET.get("nearby") != "0"
    sections = concert_search.concert_search(
        query,
        _page_param(request, "page_upcoming"),
        _page_param(request, "page_past"),
        year=year,
        city=city,
        area=home_area if nearby else None,
    )
    for section in sections.values():
        if section["results"]:
            section["results"] = concert_search.mark_tracked_across_sources(
                request.user,
                helpers.enrich_items_with_user_data(
                    request, section["results"], "search"
                ),
            )
    context = {
        "data": {},
        "sections": sections,
        "query": query,
        "media_type": MediaTypes.CONCERT.value,
        "layout": layout,
        "search_types": search_types,
        "year": year or "",
        "city": city or "",
        "home_area": home_area,
        "nearby": nearby,
    }
    return render(request, "app/search.html", context)
