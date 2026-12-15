"""The Item model: one piece of media as known to a metadata provider."""

import logging
import uuid

from django.db import models, transaction
from django.db.models import (
    CheckConstraint,
    Q,
    UniqueConstraint,
)

import events
from app import providers
from app.mixins import CalendarTriggerMixin
from app.models.choices import MediaTypes, Sources

logger = logging.getLogger(__name__)


class Item(CalendarTriggerMixin, models.Model):
    """Model to store basic information about media items."""

    # limited by uuid for manual entries
    media_id = models.CharField(max_length=36)
    source = models.CharField(
        max_length=20,
        choices=Sources,
    )
    media_type = models.CharField(
        max_length=15,
        choices=MediaTypes,
        default=MediaTypes.MOVIE.value,
    )
    title = models.TextField()
    title_en = models.TextField(
        blank=True,
        default="",
        help_text="English title, from TMDB's translations data. Empty when "
        "unavailable (non-TMDB sources, or no English translation entry).",
    )
    image = models.URLField()  # if add default, custom media entry will show the value
    season_number = models.PositiveIntegerField(null=True, blank=True)
    episode_number = models.PositiveIntegerField(null=True, blank=True)
    # Facts denormalised from provider metadata (see app.item_facts).
    runtime_minutes = models.PositiveIntegerField(null=True, blank=True)
    release_year = models.PositiveSmallIntegerField(null=True, blank=True)
    genres = models.JSONField(default=list, blank=True)
    facts_checked_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        """Meta options for the model."""

        constraints = [
            # Ensures items without season/episode numbers are unique
            UniqueConstraint(
                fields=["media_id", "source", "media_type"],
                condition=Q(season_number__isnull=True, episode_number__isnull=True),
                name="unique_item_without_season_episode",
            ),
            # Ensures seasons are unique within a show
            UniqueConstraint(
                fields=["media_id", "source", "media_type", "season_number"],
                condition=Q(season_number__isnull=False, episode_number__isnull=True),
                name="unique_item_with_season",
            ),
            # Ensures episodes are unique within a season
            UniqueConstraint(
                fields=[
                    "media_id",
                    "source",
                    "media_type",
                    "season_number",
                    "episode_number",
                ],
                condition=Q(season_number__isnull=False, episode_number__isnull=False),
                name="unique_item_with_season_episode",
            ),
            # Enforces that season items must have a season number but no episode number
            CheckConstraint(
                condition=Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.ANIME_SEASON.value,
                    ],
                    season_number__isnull=False,
                    episode_number__isnull=True,
                )
                | ~Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.ANIME_SEASON.value,
                    ],
                ),
                name="season_number_required_for_season",
            ),
            # Enforces that episode items must have both season and episode numbers
            CheckConstraint(
                condition=Q(
                    media_type__in=[
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                    season_number__isnull=False,
                    episode_number__isnull=False,
                )
                | ~Q(
                    media_type__in=[
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                ),
                name="season_and_episode_required_for_episode",
            ),
            # Prevents season/episode numbers from being set on non-season/episode
            # media types
            CheckConstraint(
                condition=Q(
                    ~Q(
                        media_type__in=[
                            MediaTypes.SEASON.value,
                            MediaTypes.EPISODE.value,
                            MediaTypes.ANIME_SEASON.value,
                            MediaTypes.ANIME_EPISODE.value,
                        ],
                    ),
                    season_number__isnull=True,
                    episode_number__isnull=True,
                )
                | Q(
                    media_type__in=[
                        MediaTypes.SEASON.value,
                        MediaTypes.EPISODE.value,
                        MediaTypes.ANIME_SEASON.value,
                        MediaTypes.ANIME_EPISODE.value,
                    ],
                ),
                name="no_season_episode_for_other_types",
            ),
            # Validate source choices
            CheckConstraint(
                condition=Q(source__in=Sources.values),
                name="%(app_label)s_%(class)s_source_valid",
            ),
            # Validate media_type choices
            CheckConstraint(
                condition=Q(media_type__in=MediaTypes.values),
                name="%(app_label)s_%(class)s_media_type_valid",
            ),
        ]
        ordering = ["media_id"]

    def __str__(self):
        """Return the name of the item."""
        return self.name_with_suffix(self.title)

    def name_with_suffix(self, title):
        """Append the season/episode suffix (if any) to an arbitrary title string.

        Shared by __str__ and display_title so a language-swapped title gets
        the same " S{n}E{n}" suffix as the default title.
        """
        name = title
        if self.season_number is not None:
            name += f" S{self.season_number}"
            if self.episode_number is not None:
                name += f"E{self.episode_number}"
        return name

    @classmethod
    def generate_manual_id(cls):
        """Generate a new ID for manual items.

        Uses a UUID to ensure uniqueness.
        """
        return str(uuid.uuid4())

    def fetch_releases(self, delay):
        """Fetch releases for the item."""
        if self._disable_calendar_triggers:
            return

        season_parent_types = {
            MediaTypes.SEASON.value: MediaTypes.TV.value,
            MediaTypes.ANIME_SEASON.value: MediaTypes.ANIME_SERIES.value,
        }
        parent_media_type = season_parent_types.get(self.media_type)

        if parent_media_type:
            # Get or create the parent show item for this season
            try:
                parent_item = Item.objects.get(
                    media_id=self.media_id,
                    source=self.source,
                    media_type=parent_media_type,
                )
            except Item.DoesNotExist:
                # Get metadata for the parent show
                parent_metadata = providers.services.get_media_metadata(
                    parent_media_type,
                    self.media_id,
                    self.source,
                )
                parent_item = Item.objects.create(
                    media_id=self.media_id,
                    source=self.source,
                    media_type=parent_media_type,
                    title=parent_metadata["title"],
                    title_en=parent_metadata.get("title_en", ""),
                    image=parent_metadata["image"],
                )
                logger.info(
                    "Created %s item %s for season %s",
                    parent_media_type,
                    parent_item,
                    self,
                )

            # Process the parent item instead of the season
            items_to_process = [parent_item]
        else:
            items_to_process = [self]

        item_ids = [item.id for item in items_to_process]
        if delay:
            # Queue after commit: a worker picking the task up earlier would
            # not see the items yet and reload every item instead.
            transaction.on_commit(
                lambda ids=item_ids: events.tasks.reload_calendar.delay(item_ids=ids),
            )
        else:
            events.tasks.reload_calendar(item_ids=item_ids)
