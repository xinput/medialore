import json
import logging
from datetime import UTC

import apprise
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone
from pywebpush import WebPushException, webpush

from app.models import (
    SEASON_MEDIA_TYPES,
    TV,
    AnimeSeason,
    AnimeSeries,
    MediaTypes,
    Season,
)
from app.templatetags import app_tags
from events.models import INACTIVE_TRACKING_STATUSES, Event, NotificationDelivery
from events.vapid import get_vapid_keys, get_vapid_subject
from users.notification_urls import allowed_notification_urls

logger = logging.getLogger(__name__)

# Season media type -> (series model, season model). A season release is
# announced while the user tracks the series, unless that season or an
# earlier one was dropped - the same rule for TV and TVDB-backed anime.
SEASON_TRACKING_MODELS = {
    MediaTypes.SEASON.value: (TV, Season),
    MediaTypes.ANIME_SEASON.value: (AnimeSeries, AnimeSeason),
}

# Notification section headers for types whose raw value reads badly.
# How far back send_releases looks for releases not yet delivered. It has
# to outlast a run delayed behind a long task on the single Celery worker
# (reload_calendar can take hours), or a release would be skipped forever.
RELEASE_LOOKBACK = timezone.timedelta(hours=24)

NOTIFICATION_HEADERS = {
    MediaTypes.SEASON.value: "TV Shows",
    MediaTypes.ANIME_SEASON.value: "Anime",
}


def send_releases():
    """Send notifications for recently released media."""
    now = timezone.now()
    lookback_start = now - RELEASE_LOOKBACK

    # Get users who should receive notifications
    users = (
        get_user_model()
        .objects.filter(
            Q(~Q(notification_urls="")) | Q(push_notifications_enabled=True),
            release_notifications_enabled=True,
        )
        .prefetch_related("notification_excluded_items")
    )

    if not users.exists():
        return "No users with release notifications enabled"

    # Find events that were released recently and haven't been notified yet
    base_queryset = Event.objects.filter(
        datetime__gte=lookback_start,
        datetime__lte=now,
        notification_sent=False,
    ).select_related("item")

    events = Event.objects.sort_with_sentinel_last(base_queryset)

    if not events.exists():
        return "No recent releases found"

    result = send_notifications(
        events=events,
        users=users,
        title="🔔 Medialore: New Releases Available! 🔔",
        record_deliveries=True,
    )

    # Mark events as notified
    if result["event_ids"]:
        Event.objects.filter(id__in=result["event_ids"]).update(
            notification_sent=True,
        )
        logger.info("Marked %s events as notified", len(result["event_ids"]))

    return f"{result['event_count']} recent releases processed"


def send_daily_digest():
    """Send daily digest of today's releases to users."""
    # Get current date in the timezone defined in settings
    now_in_current_tz = timezone.localtime()

    # Create start and end of today in the current timezone
    today_start = now_in_current_tz.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    today_end = today_start + timezone.timedelta(days=1)

    # Convert back to UTC for database query
    today_start_utc = today_start.astimezone(UTC)
    today_end_utc = today_end.astimezone(UTC)

    # Get users who have enabled daily digest
    users = (
        get_user_model()
        .objects.filter(
            Q(~Q(notification_urls="")) | Q(push_notifications_enabled=True),
            daily_digest_enabled=True,
        )
        .prefetch_related("notification_excluded_items")
    )

    if not users.exists():
        return "No users with daily digest enabled"

    # Get today's events using the converted UTC times
    base_queryset = Event.objects.filter(
        datetime__gte=today_start_utc,
        datetime__lt=today_end_utc,
    ).select_related("item")

    events = Event.objects.sort_with_sentinel_last(base_queryset)

    if not events.exists():
        return "No releases scheduled for today"

    title = "📆 Medialore: Today's Releases 📆"

    result = send_notifications(
        events=events,
        users=users,
        title=title,
    )

    return f"Daily digest sent for {result['event_count']} releases"


def send_notifications(events, users, title, *, record_deliveries=False):
    """Process events and send notifications to appropriate users.

    Args:
        events: QuerySet of Event objects
        users: QuerySet of User objects
        title: Notification title
        record_deliveries: Skip events a user already received, record each
            successful delivery, and return in event_ids only the events
            every target user has received.

    Returns:
        Dictionary with results information
    """
    event_count = events.count()
    logger.info(
        "Found %s users with this type of notifications enabled",
        users.count(),
    )
    logger.info("Found %s events for notification", event_count)

    # Create event lookup for quick access
    events_by_item_and_content = {}
    event_ids = []

    for event in events:
        key = (event.item.id, event.content_number)
        events_by_item_and_content[key] = event
        event_ids.append(event.id)

    user_releases = get_user_releases(
        users=users,
        target_events=events_by_item_and_content,
    )

    if record_deliveries:
        user_releases = drop_delivered_releases(user_releases)

    delivered_user_ids = deliver_notifications(
        user_releases,
        users,
        title,
        record_deliveries=record_deliveries,
    )

    if record_deliveries:
        # An event stays pending while any target user still lacks it.
        pending_event_ids = {
            event.id
            for user_id, releases in user_releases.items()
            if user_id not in delivered_user_ids
            for event in releases
        }
        event_ids = [
            event_id for event_id in event_ids if event_id not in pending_event_ids
        ]

    return {
        "event_count": event_count,
        "event_ids": event_ids,
    }


def drop_delivered_releases(user_releases):
    """Remove the events each user has already received."""
    event_ids = {event.id for releases in user_releases.values() for event in releases}
    delivered = set(
        NotificationDelivery.objects.filter(
            event_id__in=event_ids,
            user_id__in=user_releases.keys(),
        ).values_list("user_id", "event_id"),
    )
    remaining = {}
    for user_id, releases in user_releases.items():
        pending = [event for event in releases if (user_id, event.id) not in delivered]
        if pending:
            remaining[user_id] = pending
    return remaining


def get_user_releases(users, target_events):
    """Get user releases with optimized queries that avoid N+1 problems."""
    user_exclusions = {}
    for user in users:
        user_exclusions[user.id] = set(
            user.notification_excluded_items.values_list("id", flat=True),
        )

    user_enabled_types = {}
    for user in users:
        user_enabled_types[user.id] = user.get_active_media_types()

    user_tracking_data = get_all_user_tracking_data(
        users,
        target_events,
        user_exclusions,
    )
    user_releases = {}
    for user in users:
        user_events = []
        enabled_types = user_enabled_types[user.id]
        excluded_items = user_exclusions.get(user.id, set())

        for event in target_events.values():
            # Check if user has excluded this item
            if event.item.id in excluded_items:
                continue

            # Check if user is tracking this media type
            if event.item.media_type not in enabled_types:
                continue

            # Skip season 0 (specials) for users who hide them
            if user.hide_specials and event.item.season_number == 0:
                continue

            # Check if user is tracking this item
            if is_user_tracking_item(
                user,
                event.item,
                user_tracking_data,
            ):
                user_events.append(event)

        if user_events:
            user_releases[user.id] = user_events

    return user_releases


def get_all_user_tracking_data(users, target_events, user_exclusions):
    """Get all user tracking data for the specified users and events."""
    user_ids = [user.id for user in users]

    # Group items by media type
    items_by_type = {}
    season_items = []
    for event in target_events.values():
        media_type = event.item.media_type

        if media_type in SEASON_MEDIA_TYPES:
            season_items.append(event.item)
            continue

        if media_type not in items_by_type:
            items_by_type[media_type] = []

        items_by_type[media_type].append(event.item.id)

    # Pre-fetch all tracking data for each media type
    tracking_data = {}

    for media_type, item_ids_for_type in items_by_type.items():
        media_model = apps.get_model(
            app_label="app",
            model_name=media_type.capitalize(),
        )

        # Get all user-item combinations for this media type
        media_objects = media_model.objects.filter(
            user_id__in=user_ids,
            item_id__in=item_ids_for_type,
        ).select_related("item")

        # Store in lookup format: (user_id, item_id) -> media_object
        for media_obj in media_objects:
            key = (media_obj.user_id, media_obj.item_id)
            tracking_data[key] = media_obj

    # Handle TV and anime seasons separately
    tv_tracking_data = get_tv_tracking_data(users, season_items, user_exclusions)
    tracking_data.update(tv_tracking_data)

    return tracking_data


def get_tv_tracking_data(users, season_items, user_exclusions):
    """Get tracking data for TV and anime seasons through their series."""
    user_ids = [user.id for user in users]
    tracking_data = {}

    for media_type, (series_model, season_model) in SEASON_TRACKING_MODELS.items():
        items = [item for item in season_items if item.media_type == media_type]
        if not items:
            continue

        media_ids = list({item.media_id for item in items})

        # Pre-fetch all series and seasons
        tv_lookup, season_lookup = build_tv_lookups(
            user_ids,
            media_ids,
            user_exclusions,
            series_model=series_model,
            season_model=season_model,
        )

        tracking_data.update(
            determine_season_tracking_status(
                items,
                user_ids,
                tv_lookup,
                season_lookup,
            ),
        )

    return tracking_data


def build_tv_lookups(
    user_ids,
    media_ids,
    user_exclusions,
    *,
    series_model=TV,
    season_model=Season,
):
    """Build lookup structures for series (TV or anime) and their seasons."""
    tv_shows = series_model.objects.filter(
        user_id__in=user_ids,
        item__media_id__in=media_ids,
    ).select_related("item")

    seasons = season_model.objects.filter(
        user_id__in=user_ids,
        item__media_id__in=media_ids,
    ).select_related("item")

    tv_lookup = {}  # (user_id, media_id) -> TV object
    season_lookup = {}  # (user_id, media_id) -> list of Season objects

    # Build TV lookup
    for tv in tv_shows:
        if tv.item.id not in user_exclusions.get(tv.user.id, set()):
            key = (tv.user_id, tv.item.media_id)
            tv_lookup[key] = tv

    # Build season lookup
    for season in seasons:
        if season.item.id not in user_exclusions.get(season.user.id, set()):
            key = (season.user_id, season.item.media_id)
            if key not in season_lookup:
                season_lookup[key] = []
            season_lookup[key].append(season)

    return tv_lookup, season_lookup


def determine_season_tracking_status(season_items, user_ids, tv_lookup, season_lookup):
    """Determine tracking status for each season item."""
    tracking_data = {}

    for season_item in season_items:
        for user_id in user_ids:
            is_tracking = check_user_season_tracking(
                user_id,
                season_item,
                tv_lookup,
                season_lookup,
            )

            if is_tracking is not None:
                item_key = (user_id, season_item.id)
                tracking_data[item_key] = is_tracking

    return tracking_data


def check_user_season_tracking(user_id, season_item, tv_lookup, season_lookup):
    """Check if a user is tracking a specific season.

    Returns:
        bool: True if tracking, False if not tracking, None if no TV show found
    """
    tv_key = (user_id, season_item.media_id)
    season_key = (user_id, season_item.media_id)

    # Check if user has the TV show and it's active
    tv_show = tv_lookup.get(tv_key)
    if not tv_show or tv_show.status in INACTIVE_TRACKING_STATUSES:
        return None

    # Check for dropped seasons
    user_seasons = season_lookup.get(season_key, [])
    dropped_seasons = [
        s
        for s in user_seasons
        if s.status in INACTIVE_TRACKING_STATUSES
        and s.item.season_number <= season_item.season_number
    ]

    if dropped_seasons:
        first_dropped = min(dropped_seasons, key=lambda s: s.item.season_number)
        return season_item.season_number < first_dropped.item.season_number

    return True


def is_user_tracking_item(user, item, user_tracking_data):
    """Check if user is tracking item using pre-fetched data."""
    media_type = item.media_type

    # Handle TV and anime seasons
    if media_type in SEASON_MEDIA_TYPES:
        key = (user.id, item.id)
        return user_tracking_data.get(key, False)

    key = (user.id, item.id)
    media_obj = user_tracking_data.get(key)

    if not media_obj:
        return False

    return media_obj.status not in INACTIVE_TRACKING_STATUSES


def deliver_notifications(user_releases, users, title, *, record_deliveries=False):
    """Deliver notifications to users using calendar logic.

    Args:
        user_releases: Dictionary mapping user IDs to lists of events
        users: QuerySet of User objects
        title: Notification title
        record_deliveries: Save a NotificationDelivery per event as soon as
            a user is served, so a run that dies later does not resend.

    Returns:
        Set of IDs of the users the notification reached. A user counts as
        reached when any channel succeeded, or when no channel was tried.
    """
    # Create user lookup
    users_by_id = {user.id: user for user in users}
    delivered_user_ids = set()

    for user_id, releases in user_releases.items():
        if not releases:
            continue

        user = users_by_id.get(user_id)
        if not user:
            logger.error("User %s not found", user_id)
            continue

        notification_body = format_notification(releases=releases)

        # Apprise delivery (existing channel)
        urls = [
            url.strip() for url in user.notification_urls.splitlines() if url.strip()
        ]
        # None: not attempted; True/False: the channel's outcome.
        channel_results = []
        if urls:
            channel_results.append(
                send_user_notification(user, urls, title, notification_body),
            )

        if user.push_notifications_enabled:
            channel_results.append(push_releases_to_user(user, releases))

        attempted = [result for result in channel_results if result is not None]
        if attempted and not any(attempted):
            continue

        delivered_user_ids.add(user_id)
        if record_deliveries:
            NotificationDelivery.objects.bulk_create(
                [
                    NotificationDelivery(event_id=event.id, user_id=user_id)
                    for event in releases
                ],
                ignore_conflicts=True,
            )

    return delivered_user_ids


def format_release_title(event):
    """Format a single release as a plain title string (name + time, no icon)."""
    if event.is_sentinel_time:
        return str(event)

    local_dt = timezone.localtime(event.datetime)
    time_str = local_dt.strftime("%H:%M")
    return f"{event} ({time_str})"


def format_notification(releases):
    """Format notification text for releases.

    Args:
        releases: List of Event objects to include in the notification

    Returns:
        Formatted notification text as a string
    """
    # Group releases by media type
    releases_by_type = {}
    for event in releases:
        media_type = event.item.media_type
        if media_type not in releases_by_type:
            releases_by_type[media_type] = []
        releases_by_type[media_type].append(event)

    # Format the notification body
    notification_body = []

    notification_body.append("--------------------------------------------")

    # Add releases grouped by media type
    for media_type, media_events in releases_by_type.items():
        icon = app_tags.unicode_icon(media_type)

        # Add a header for each media type with icon
        header = NOTIFICATION_HEADERS.get(media_type, media_type.upper())
        notification_body.append(f"{icon}  {header}")

        for event in media_events:
            if event.is_sentinel_time:
                # Don't show time for sentinel times
                notification_body.append(f"  • {event}")
            else:
                # Convert to local timezone and format
                local_dt = timezone.localtime(event.datetime)
                time_str = local_dt.strftime("%H:%M")
                notification_body.append(f"  • {event} ({time_str})")

        # Add a blank line between media types
        notification_body.append("")

    notification_body.append("Enjoy your media!")

    return "\n".join(notification_body)


def push_releases_to_user(user, releases):
    """Send one Web Push per release.

    A batched digest is too noisy as an iOS push banner, so each release
    gets its own push.

    Returns:
        True if every release was pushed, False if a push failed, None if
        the user has no registered device.
    """
    push_ok = True
    for event in releases:
        sent = send_push_to_user(
            user,
            title=format_release_title(event),
            body="",
            url="/",
        )
        if sent:
            logger.info(
                "Sent push notification to %s device(s) for %s",
                sent,
                user.username,
            )
        else:
            push_ok = False

    if push_ok:
        return True
    if user.push_subscriptions.exists():
        return False
    return None


def send_user_notification(user, urls, title, body):
    """Send a notification to a specific user.

    Args:
        user: User object
        urls: List of notification URLs
        title: Notification title
        body: Notification body

    Returns:
        True if Apprise delivered it, False if it failed, None if the user
        has no allowed URLs.
    """
    urls = allowed_notification_urls(user, urls)
    if not urls:
        return None

    apobj = apprise.Apprise()
    for url in urls:
        apobj.add(url)

    try:
        result = apobj.notify(title=title, body=body)

        if result:
            logger.info(
                "Notification sent to %s",
                user.username,
            )
        else:
            logger.error(
                "Failed to send notification to %s",
                user.username,
            )
    except Exception:
        logger.exception("Error sending notification to %s", user.username)
        return False
    else:
        return bool(result)


def send_push_to_user(user, title, body, url):
    """Send a Web Push notification to every subscription the user has registered.

    Returns the number of subscriptions successfully notified.
    """
    subscriptions = list(user.push_subscriptions.all())
    if not subscriptions:
        return 0

    payload = json.dumps({"title": title, "body": body, "url": url})
    _, vapid_private_key = get_vapid_keys()
    vapid_claims = {"sub": get_vapid_subject()}
    sent = 0

    for subscription in subscriptions:
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {
                        "p256dh": subscription.p256dh,
                        "auth": subscription.auth,
                    },
                },
                data=payload,
                vapid_private_key=vapid_private_key,
                vapid_claims=dict(vapid_claims),
            )
            sent += 1
        except WebPushException as exc:
            status_code = getattr(exc.response, "status_code", None)
            if status_code in (404, 410):
                logger.info(
                    "Push subscription expired for %s, deleting",
                    user.username,
                )
                subscription.delete()
            else:
                logger.exception(
                    "Failed to send push notification to %s",
                    user.username,
                )
        except Exception:
            logger.exception(
                "Unexpected error sending push notification to %s",
                user.username,
            )

    return sent
