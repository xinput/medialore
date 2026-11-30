import json
import logging

import apprise
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.core.cache import cache
from django.db import IntegrityError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import pluralize
from django.utils.translation import get_language_info
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_celery_beat.models import PeriodicTask

import app
from app.models import Item, MediaTypes
from app.providers import tmdb
from app.providers.services import ProviderAPIError
from app.views import dashboard
from events.models import PushSubscription
from events.notifications import send_push_to_user
from events.vapid import get_vapid_keys
from users.forms import NotificationSettingsForm, PasswordChangeForm, UserUpdateForm
from users.models import (
    DateFormatChoices,
    QuickWatchDateChoices,
    TimeFormatChoices,
    TitleLanguageChoices,
    WeekStartDayChoices,
)
from users.notification_urls import allowed_notification_urls

logger = logging.getLogger(__name__)


@require_http_methods(["GET", "POST"])
def account(request):
    """Update the user's account and import/export data."""
    user_form = UserUpdateForm(instance=request.user)
    password_form = PasswordChangeForm(user=request.user)

    if request.method == "POST":
        # Handle username update
        if "username" in request.POST:
            user_form = UserUpdateForm(request.POST, instance=request.user)

            if user_form.is_valid():
                user_form.save()
                messages.success(request, "Your profile has been updated!")
                logger.info(
                    "Successful profile change for user: %s",
                    request.user.username,
                )
                return redirect("account")
            logger.warning(
                "Failed profile change for user: %s - %s",
                request.user.username,
                list(user_form.errors.keys()),
            )

        # Handle password update
        elif any(
            key in request.POST
            for key in ["old_password", "new_password1", "new_password2"]
        ):
            password_form = PasswordChangeForm(user=request.user, data=request.POST)

            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(
                    request,
                    user,
                )
                messages.success(request, "Your password has been updated!")
                logger.info(
                    "Successful password change for user: %s",
                    request.user.username,
                )
                return redirect("account")
            logger.warning(
                "Failed password change for user: %s - %s",
                request.user.username,
                list(password_form.errors.keys()),
            )

    context = {
        "user_form": user_form,
        "password_form": password_form,
    }

    return render(request, "users/account.html", context)


@require_http_methods(["GET", "POST"])
def notifications(request):
    """Render the notifications settings page."""
    if request.method == "POST":
        form = NotificationSettingsForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Notification settings updated successfully!")
        else:
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, f"{error}")

        return redirect("notifications")

    form = NotificationSettingsForm(instance=request.user)

    return render(
        request,
        "users/notifications.html",
        {
            "form": form,
            "vapid_public_key": get_vapid_keys()[0],
        },
    )


@require_GET
def search_items(request):
    """Search for items to exclude from notifications."""
    query = request.GET.get("q", "").strip()

    if not query or len(query) <= 1:
        return render(
            request,
            "users/components/search_results.html",
        )

    # Search for items that match the query
    items = (
        Item.objects.filter(
            Q(title__icontains=query),
        )
        .exclude(
            id__in=request.user.notification_excluded_items.values_list(
                "id",
                flat=True,
            ),
        )
        .distinct()[:10]
    )

    return render(
        request,
        "users/components/search_results.html",
        {"items": items, "query": query},
    )


@require_POST
def exclude_item(request):
    """Exclude an item from notifications."""
    item_id = request.POST["item_id"]
    item = get_object_or_404(Item, id=item_id)
    request.user.notification_excluded_items.add(item)

    # Return the updated excluded items list
    excluded_items = request.user.notification_excluded_items.all()

    return render(
        request,
        "users/components/excluded_items.html",
        {"excluded_items": excluded_items},
    )


@require_POST
def include_item(request):
    """Remove an item from the exclusion list."""
    item_id = request.POST["item_id"]
    item = get_object_or_404(Item, id=item_id)
    request.user.notification_excluded_items.remove(item)

    # Return the updated excluded items list
    excluded_items = request.user.notification_excluded_items.all()

    return render(
        request,
        "users/components/excluded_items.html",
        {"excluded_items": excluded_items},
    )


@require_GET
def test_notification(request):
    """Send a test notification to the user."""
    try:
        # Create Apprise instance
        apobj = apprise.Apprise()

        # Add all notification URLs
        notification_urls = [
            url.strip()
            for url in request.user.notification_urls.splitlines()
            if url.strip()
        ]
        if not notification_urls:
            messages.error(request, "No notification URLs configured.")
            return redirect("notifications")

        notification_urls = allowed_notification_urls(request.user, notification_urls)
        if not notification_urls:
            messages.error(
                request,
                "Your notification URLs point to internal addresses and were skipped.",
            )
            return redirect("notifications")

        for url in notification_urls:
            apobj.add(url)

        # Send test notification
        result = apobj.notify(
            title="Medialore Test Notification",
            body=(
                "This is a test notification from Medialore. "
                "If you're seeing this, your notifications are working correctly!"
            ),
        )

        if result:
            messages.success(request, "Test notification sent successfully!")
        else:
            messages.error(request, "Failed to send test notification.")
    except Exception:
        logger.exception("Error sending notification")

    return redirect("notifications")


@require_POST
def push_subscribe(request):
    """Store a browser's Web Push subscription for the current user."""
    try:
        data = json.loads(request.body)
        endpoint = data["endpoint"]
        keys = data["keys"]
    except (json.JSONDecodeError, KeyError):
        return JsonResponse({"error": "Invalid payload"}, status=400)

    PushSubscription.objects.update_or_create(
        user=request.user,
        endpoint=endpoint,
        defaults={
            "p256dh": keys["p256dh"],
            "auth": keys["auth"],
        },
    )
    return JsonResponse({"status": "subscribed"})


@require_POST
def push_unsubscribe(request):
    """Remove a browser's Web Push subscription."""
    try:
        data = json.loads(request.body)
        endpoint = data["endpoint"]
    except (json.JSONDecodeError, KeyError):
        return JsonResponse({"error": "Invalid payload"}, status=400)

    PushSubscription.objects.filter(
        user=request.user,
        endpoint=endpoint,
    ).delete()
    return JsonResponse({"status": "unsubscribed"})


@require_GET
def test_push(request):
    """Send a test Web Push notification to all of the user's subscriptions."""
    sent = send_push_to_user(
        request.user,
        title="Medialore Test Push",
        body="This is a test push notification. If you're seeing this, it's working!",
        url="/",
    )

    if sent:
        messages.success(request, "Test push notification sent successfully!")
    else:
        messages.error(
            request,
            'No browser push subscriptions found. Click "Subscribe this browser" first.',  # noqa: E501
        )

    return redirect("notifications")


def get_instance_title_language_name():
    """Return the human-readable name of the instance's TMDB_LANG setting.

    Falls back to the raw code if Django's locale registry doesn't
    recognize it (e.g. a region-qualified code like "de-DE").
    """
    try:
        return get_language_info(settings.TMDB_LANG)["name"]
    except KeyError:
        return settings.TMDB_LANG


def region_disabled(region):
    """Return whether a watch region is unset or disabled ("")."""
    return not region or region == "UNSET"


def get_region_providers(region):
    """Return a region's providers, or None when unset or the lookup fails."""
    if region_disabled(region):
        return None
    try:
        return tmdb.region_providers(region)
    except ProviderAPIError:
        logger.warning("Could not load watch providers for region %s", region)
        return None


def clean_streaming_services(raw_ids, providers):
    """Return posted provider ids that exist in providers, in posted order."""
    valid_ids = {provider["provider_id"] for provider in providers}
    selected = []
    for raw_id in raw_ids:
        try:
            provider_id = int(raw_id)
        except ValueError:
            continue
        if provider_id in valid_ids and provider_id not in selected:
            selected.append(provider_id)
    return selected


def update_streaming_services(user, post):
    """Apply the posted streaming services; leave them if they were not shown."""
    if region_disabled(user.watch_provider_region):
        user.streaming_services = []
    elif "streaming_services_present" in post:
        providers = get_region_providers(user.watch_provider_region)
        if providers:
            user.streaming_services = clean_streaming_services(
                post.getlist("streaming_services"),
                providers,
            )


@require_http_methods(["GET", "POST"])
def preferences(request):
    """Render the preferences settings page."""
    no_preference_field_yet = (
        MediaTypes.EPISODE.value,
        MediaTypes.ANIME_SEASON.value,
        MediaTypes.ANIME_EPISODE.value,
    )
    media_types = [
        mt
        for mt in MediaTypes.values
        if mt not in no_preference_field_yet
        and app.helpers.model_exists("app", mt)
    ]
    watch_provider_regions = tmdb.watch_provider_regions()

    if request.method == "GET":
        region = request.user.watch_provider_region
        streaming_providers = get_region_providers(region) or []
        return render(
            request,
            "users/preferences.html",
            {
                "media_types": media_types,
                "quick_watch_date_choices": QuickWatchDateChoices.choices,
                "date_format_choices": DateFormatChoices.choices,
                "time_format_choices": TimeFormatChoices.choices,
                "week_start_day_choices": WeekStartDayChoices.choices,
                "title_language_choices": TitleLanguageChoices.choices,
                "instance_title_language_name": get_instance_title_language_name(),
                "watch_provider_choices": watch_provider_regions,
                "streaming_providers": streaming_providers,
                "selected_streaming_names": [
                    provider["provider_name"]
                    for provider in streaming_providers
                    if provider["provider_id"] in request.user.streaming_services
                ],
                "region_disabled": region_disabled(region),
                "home_section_choices_json": json.dumps(
                    [
                        {"key": key, "label": label}
                        for key, label in dashboard.home_section_choices(request.user)
                    ]
                ),
            },
        )

    # Prevent demo users from updating preferences
    if request.user.is_demo:
        messages.error(request, "This section is view-only for demo accounts.")
        return redirect("preferences")

    # Process form submission
    request.user.clickable_media_cards = "clickable_media_cards" in request.POST
    request.user.obfuscate_unseen_episodes = "obfuscate_unseen_episodes" in request.POST
    request.user.quick_watch_date = request.POST.get(
        "quick_watch_date",
        QuickWatchDateChoices.CURRENT_DATE,
    )
    request.user.progress_bar = "progress_bar" in request.POST
    request.user.hide_completed_recommendations = (
        "hide_completed_recommendations" in request.POST
    )
    request.user.hide_zero_rating = "hide_zero_rating" in request.POST
    request.user.hide_specials = "hide_specials" in request.POST
    request.user.date_format = request.POST.get(
        "date_format",
        DateFormatChoices.ISO,
    )
    request.user.time_format = request.POST.get(
        "time_format",
        TimeFormatChoices.HOUR_24,
    )
    week_start_day = request.POST.get("week_start_day")
    if week_start_day in WeekStartDayChoices.values:
        request.user.week_start_day = week_start_day
    title_language = request.POST.get("title_language")
    if title_language in TitleLanguageChoices.values:
        request.user.title_language = title_language
    media_types_checked = request.POST.getlist("media_types_checkboxes")

    provider_region = request.POST.get("watch_provider_region", "")
    if provider_region in [region[0] for region in watch_provider_regions]:
        request.user.watch_provider_region = provider_region
    else:
        request.user.watch_provider_region = "UNSET"

    update_streaming_services(request.user, request.POST)

    order = request.POST.getlist("home_section_order")
    if order:
        request.user.home_section_order = [
            key for key in dict.fromkeys(order) if key in dashboard.HOME_SECTION_ORDER
        ]

    # Update user preferences for each media type
    for media_type in media_types:
        setattr(
            request.user,
            f"{media_type}_enabled",
            media_type in media_types_checked,
        )

    # Save changes and redirect
    request.user.save()
    messages.success(request, "Settings updated.")

    return redirect("preferences")


@require_GET
def integrations(request):
    """Render the integrations settings page."""
    return render(request, "users/integrations.html")


@require_GET
def import_data(request):
    """Render the import data settings page."""
    import_tasks = request.user.get_import_tasks()
    return render(request, "users/import_data.html", {"import_tasks": import_tasks})


@require_GET
def export_data(request):
    """Render the export data settings page."""
    return render(request, "users/export_data.html")


@require_GET
def advanced(request):
    """Render the advanced settings page."""
    return render(request, "users/advanced.html")


@require_GET
def about(request):
    """Render the about page."""
    return render(request, "users/about.html", {"version": settings.VERSION})


@require_POST
def delete_import_schedule(request):
    """Delete an import schedule."""
    task_name = request.POST.get("task_name")
    # Compare the parsed user_id: a substring match on '"user_id": 1' also
    # matches the tasks of users 10, 11, 100 and so on.
    task = PeriodicTask.objects.filter(name=task_name).first()
    try:
        owner_id = json.loads(task.kwargs).get("user_id") if task else None
    except (TypeError, ValueError, AttributeError):
        owner_id = None
    if owner_id == request.user.id:
        task.delete()
        messages.success(request, "Import schedule deleted.")
    else:
        messages.error(request, "Import schedule not found.")
    return redirect("import_data")


@require_POST
def regenerate_token(request):
    """Regenerate the token for the user."""
    while True:
        try:
            request.user.regenerate_token()
            messages.success(request, "Token regenerated successfully.")
            break
        except IntegrityError:
            continue
    return redirect("integrations")


@require_POST
def update_plex_usernames(request):
    """Update the Plex usernames for the user."""
    usernames = request.POST.get("plex_usernames", "")

    username_list = [u.strip() for u in usernames.split(",") if u.strip()]

    seen = set()
    deduplicated_usernames = [
        u for u in username_list if not (u in seen or seen.add(u))
    ]

    # Reconstruct with comma-space separation
    cleaned_usernames = ", ".join(deduplicated_usernames)

    if cleaned_usernames != request.user.plex_usernames:
        request.user.plex_usernames = cleaned_usernames
        request.user.save(update_fields=["plex_usernames"])
        messages.success(request, "Plex usernames updated successfully")

    return redirect("integrations")


@require_POST
def update_jellyfin_webhook_events(request):
    """Update optional Jellyfin webhook event handling for the user."""
    request.user.jellyfin_mark_played_enabled = (
        "jellyfin_mark_played_enabled" in request.POST
    )
    request.user.jellyfin_mark_unplayed_enabled = (
        "jellyfin_mark_unplayed_enabled" in request.POST
    )
    request.user.save(
        update_fields=[
            "jellyfin_mark_played_enabled",
            "jellyfin_mark_unplayed_enabled",
        ],
    )
    messages.success(request, "Jellyfin webhook settings updated successfully")

    return redirect("integrations")


@require_POST
def clear_search_cache(request):
    """Clear all cached search entries."""
    deleted = cache.delete_pattern("search_*")

    messages.success(
        request,
        f"Successfully cleared {deleted} search entr{pluralize(deleted, 'y,ies')}",
    )
    logger.info(
        "Successfully cleared %s search entries",
        deleted,
    )

    return redirect("advanced")
