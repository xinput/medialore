from datetime import UTC, datetime

from django.conf import settings
from django.db import models
from django.db.models import (
    Case,
    IntegerField,
    Min,
    OuterRef,
    Q,
    Subquery,
    UniqueConstraint,
    Value,
    When,
)
from django.utils import timezone

from app import config
from app.models import (
    SEASON_MEDIA_TYPES,
    SERIES_MEDIA_TYPES,
    TV,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Season,
    Status,
)

# Statuses that represent inactive tracking
# will be ignored when creating events
INACTIVE_TRACKING_STATUSES = [
    Status.PAUSED.value,
    Status.DROPPED.value,
]


class SentinelDatetime:
    """Sentinel time for event without a specific time."""

    YEAR = 9999
    MONTH = 12
    DAY = 31
    HOUR = 11
    MINUTE = 59
    SECOND = 59
    MICROSECOND = 999999


class EventManager(models.Manager):
    """Custom manager for the Event model."""

    def get_user_events(self, user, first_day, last_day):
        """Get all upcoming media events of the specified user."""
        start_datetime = timezone.make_aware(
            datetime.combine(first_day, datetime.min.time()),
        )
        end_datetime = timezone.make_aware(
            datetime.combine(last_day, datetime.max.time()),
        )

        enabled_types = user.get_enabled_media_types()
        non_tv_types = [
            media_type
            for media_type in enabled_types
            if media_type not in SERIES_MEDIA_TYPES | SEASON_MEDIA_TYPES
        ]

        # Build base query for non-TV media types
        user_query = Q()
        active_status_query = Q()

        for media_type in non_tv_types:
            user_query |= Q(**{f"item__{media_type}__user": user})
            active_status_query &= ~Q(
                **{f"item__{media_type}__status__in": INACTIVE_TRACKING_STATUSES},
            )

        tv_query = self._build_tv_query(user, enabled_types)
        anime_query = self._build_anime_query(user, enabled_types)
        combined_query = (user_query & active_status_query) | tv_query | anime_query

        queryset = self.filter(
            combined_query,
            datetime__gte=start_datetime,
            datetime__lte=end_datetime,
        ).select_related("item")

        if user.hide_specials:
            queryset = queryset.exclude(item__season_number=0)

        return self.sort_with_sentinel_last(queryset)

    def _build_tv_query(self, user, enabled_types):
        """Build query for TV shows based on TV status and season statuses."""
        if not (
            MediaTypes.TV.value in enabled_types
            or MediaTypes.SEASON.value in enabled_types
        ):
            return Q()

        # Get active TV shows
        active_tv_shows = (
            TV.objects.filter(
                user=user,
                item__media_type=MediaTypes.TV.value,
            )
            .exclude(
                status__in=INACTIVE_TRACKING_STATUSES,
            )
            .values_list("item__media_id", flat=True)
        )

        if not active_tv_shows:
            return Q()

        # Subquery to find the first season with inactive status for each TV show
        first_dropped_seasons = (
            Season.objects.filter(
                user=user,
                item__media_id=OuterRef("media_id"),
                status__in=INACTIVE_TRACKING_STATUSES,
            )
            .values("item__media_id")
            .annotate(min_season=Min("item__season_number"))
            .values("min_season")
        )

        # Get all media_ids and their first dropped season numbers
        dropped_seasons = (
            Item.objects.filter(
                media_id__in=active_tv_shows,
                media_type=MediaTypes.SEASON.value,
            )
            .annotate(
                first_dropped_season=Subquery(first_dropped_seasons),
            )
            .filter(first_dropped_season__isnull=False)
            .values_list("media_id", "first_dropped_season")
        )

        # Build exclusion query
        exclude_query = Q()
        for media_id, first_dropped_season in dropped_seasons:
            exclude_query |= Q(
                item__media_type=MediaTypes.SEASON.value,
                item__media_id=media_id,
                item__season_number__gte=first_dropped_season,
            )

        return (
            Q(
                item__media_type=MediaTypes.SEASON.value,
                item__media_id__in=active_tv_shows,
            )
            & ~exclude_query
        )

    def _build_anime_query(self, user, enabled_types):
        """Build query for anime series based on series status and season statuses."""
        if MediaTypes.ANIME_SERIES.value not in enabled_types:
            return Q()

        # Get active anime series
        active_anime_series = (
            AnimeSeries.objects.filter(
                user=user,
                item__media_type=MediaTypes.ANIME_SERIES.value,
            )
            .exclude(
                status__in=INACTIVE_TRACKING_STATUSES,
            )
            .values_list("item__media_id", flat=True)
        )

        if not active_anime_series:
            return Q()

        # Subquery to find the first season with inactive status for each series
        first_dropped_seasons = (
            AnimeSeason.objects.filter(
                user=user,
                item__media_id=OuterRef("media_id"),
                status__in=INACTIVE_TRACKING_STATUSES,
            )
            .values("item__media_id")
            .annotate(min_season=Min("item__season_number"))
            .values("min_season")
        )

        # Get all media_ids and their first dropped season numbers
        dropped_seasons = (
            Item.objects.filter(
                media_id__in=active_anime_series,
                media_type=MediaTypes.ANIME_SEASON.value,
            )
            .annotate(
                first_dropped_season=Subquery(first_dropped_seasons),
            )
            .filter(first_dropped_season__isnull=False)
            .values_list("media_id", "first_dropped_season")
        )

        # Build exclusion query
        exclude_query = Q()
        for media_id, first_dropped_season in dropped_seasons:
            exclude_query |= Q(
                item__media_type=MediaTypes.ANIME_SEASON.value,
                item__media_id=media_id,
                item__season_number__gte=first_dropped_season,
            )

        return (
            Q(
                item__media_type=MediaTypes.ANIME_SEASON.value,
                item__media_id__in=active_anime_series,
            )
            & ~exclude_query
        )

    def sort_with_sentinel_last(self, queryset):
        """Sort events with sentinel time last."""
        today = timezone.now().date()
        sentinel_dt = timezone.localtime(
            datetime(
                today.year,
                today.month,
                today.day,
                SentinelDatetime.HOUR,
                SentinelDatetime.MINUTE,
                SentinelDatetime.SECOND,
                SentinelDatetime.MICROSECOND,
                tzinfo=UTC,
            ),
        )

        return queryset.annotate(
            is_sentinel=Case(
                When(
                    datetime__hour=sentinel_dt.hour,
                    datetime__minute=sentinel_dt.minute,
                    datetime__second=sentinel_dt.second,
                    then=Value(1),
                ),
                default=Value(0),
                output_field=IntegerField(),
            ),
        ).order_by("datetime__date", "is_sentinel", "datetime")


class Event(models.Model):
    """Calendar event model."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    content_number = models.IntegerField(null=True)
    datetime = models.DateTimeField()
    notification_sent = models.BooleanField(default=False)
    objects = EventManager()

    class Meta:
        """Meta class for Event model."""

        ordering = ["-datetime"]
        constraints = [
            UniqueConstraint(
                fields=["item", "content_number"],
                name="unique_item_content_number",
            ),
            UniqueConstraint(
                fields=["item"],
                condition=Q(content_number__isnull=True),
                name="unique_item_null_content_number",
            ),
        ]

    def __str__(self):
        """Return event title."""
        if self.content_number:
            return (
                f"{self.item.__str__()} "
                f"{config.get_unit(self.item.media_type, short=True)}"
                f"{self.content_number}"
            )

        return self.item.__str__()

    @property
    def readable_content_number(self):
        """Return the episode number in a readable format."""
        if self.content_number is None:
            return ""

        return (
            f"{config.get_unit(self.item.media_type, short=True)}{self.content_number}"
        )

    @property
    def is_sentinel_time(self):
        """Check if the event time is sentinel time."""
        return (
            self.datetime.hour == SentinelDatetime.HOUR
            and self.datetime.minute == SentinelDatetime.MINUTE
            and self.datetime.second == SentinelDatetime.SECOND
            and self.datetime.microsecond == SentinelDatetime.MICROSECOND
        )

    @property
    def is_max_datetime(self):
        """Check if the event datetime is sentinel datetime."""
        max_hour = 23
        return (
            self.datetime.year == SentinelDatetime.YEAR
            and self.datetime.month == SentinelDatetime.MONTH
            and self.datetime.day == SentinelDatetime.DAY
            and self.datetime.hour == max_hour
            and self.datetime.minute == SentinelDatetime.MINUTE
            and self.datetime.second == SentinelDatetime.SECOND
        )


class NotificationDelivery(models.Model):
    """A release notification that reached a user.

    Recorded per user so a run that fails for one user, or dies part-way,
    retries only the users who have not received the release yet.
    """

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="deliveries",
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta class for NotificationDelivery model."""

        constraints = [
            models.UniqueConstraint(
                fields=["event", "user"],
                name="unique_notification_delivery",
            ),
        ]

    def __str__(self):
        """Return the event and the user it was delivered to."""
        return f"{self.event} -> {self.user}"


class NowPlaying(models.Model):
    """Ephemeral live playback state for a user, driven by Plex webhooks."""

    class State(models.TextChoices):
        """Playback state choices."""

        PLAYING = "playing", "Playing"
        PAUSED = "paused", "Paused"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="now_playing",
    )
    title = models.TextField()
    subtitle = models.CharField(max_length=20, blank=True)
    image = models.URLField(blank=True)
    media_type = models.CharField(max_length=10)
    state = models.CharField(max_length=10, choices=State, default=State.PLAYING)
    progress = models.FloatField(default=0)
    # Player that sent the event, e.g. "iPhone (Jellyfin Mobile)".
    device = models.CharField(max_length=100, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        """Return a readable label."""
        if self.subtitle:
            return f"{self.title} {self.subtitle}"
        return self.title


class ResumePoint(models.Model):
    """Where a user stopped a movie or episode part way, per title.

    Written by the media-server webhooks while a title plays and when it is
    paused or stopped unfinished; removed once it is played to the end. The
    Silo plugin imports these as resume points. Titles are identified by
    their external ids, so no metadata lookup is needed to store one.
    """

    class MediaType(models.TextChoices):
        """Kinds of title a resume point can belong to."""

        MOVIE = "movie", "Movie"
        EPISODE = "episode", "Episode"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="resume_points",
    )
    # Stable per title, built by integrations.webhooks.resume.title_key.
    key = models.CharField(max_length=120)
    media_type = models.CharField(max_length=10, choices=MediaType)
    title = models.TextField(blank=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    # External ids by namespace (tmdb, imdb, tvdb); an episode's own ids.
    ids = models.JSONField(default=dict, blank=True)
    # The series' ids, for an episode.
    series_ids = models.JSONField(default=dict, blank=True)
    season = models.PositiveIntegerField(null=True, blank=True)
    episode = models.PositiveIntegerField(null=True, blank=True)
    # Share of the runtime played, from 0 up to (not including) 100.
    percent = models.FloatField()
    updated_at = models.DateTimeField()

    class Meta:
        """Meta options for the model."""

        constraints = [
            UniqueConstraint(
                fields=["user", "key"],
                name="events_resumepoint_unique_user_key",
            ),
        ]

    def __str__(self):
        """Return a readable label."""
        return f"{self.key} at {self.percent:.0f}%"


class PushSubscription(models.Model):
    """A browser's Web Push subscription for a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
    )
    endpoint = models.URLField(max_length=500, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """Return a readable label."""
        return f"{self.user.username} push subscription ({self.endpoint[:40]}...)"


class VapidKeys(models.Model):
    """The server's VAPID key pair for Web Push, created on first start.

    Used only when VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY are not set in the
    environment. Kept in the database so the pair survives container
    rebuilds: a new pair would invalidate every existing push subscription.
    """

    public_key = models.TextField()
    private_key = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """Return a readable label."""
        return f"VAPID keys ({self.created_at:%Y-%m-%d})"
