"""The abstract Media base model and the single-entry media types."""

import logging

from django.conf import settings
from django.core.validators import (
    DecimalValidator,
    MaxValueValidator,
    MinValueValidator,
)
from django.db import models
from django.utils import timezone
from model_utils import FieldTracker
from model_utils.fields import MonitorField
from simple_history.models import HistoricalRecords

import app
from app import providers
from app.models.choices import Status
from app.models.items import Item
from app.models.messages import UserMessage

logger = logging.getLogger(__name__)


class Media(models.Model):
    """Abstract model for all media types."""

    history = HistoricalRecords(
        cascade_delete_history=True,
        inherit=True,
        excluded_fields=[
            "item",
            "progressed_at",
            "user",
            "related_tv",
            "created_at",
        ],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    score = models.DecimalField(
        null=True,
        blank=True,
        max_digits=3,
        decimal_places=1,
        validators=[
            DecimalValidator(3, 1),
            MinValueValidator(0),
            MaxValueValidator(10),
        ],
    )
    progress = models.PositiveIntegerField(default=0)
    progressed_at = MonitorField(monitor="progress")
    status = models.CharField(
        max_length=20,
        choices=Status,
        default=Status.COMPLETED.value,
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        """Meta options for the model."""

        abstract = True
        ordering = ["user", "item", "-created_at"]

    def __str__(self):
        """Return the title of the media."""
        return self.item.__str__()

    def save(self, *args, **kwargs):
        """Save the media instance."""
        is_new = self.pk is None
        progress_before_hooks = self.progress

        if self.tracker.has_changed("progress"):
            self.process_progress()

        if self.tracker.has_changed("status"):
            self.process_status()

        self.reconcile_score_with_repeats()

        progress_changed_internally = self.progress != progress_before_hooks

        super().save(*args, **kwargs)

        if is_new and progress_changed_internally and self.end_date is not None:
            self._backdate_progressed_at()

    def _backdate_progressed_at(self):
        """Pin a freshly-created row's progressed_at to its end_date.

        progressed_at is a MonitorField that unconditionally overwrites
        itself to now() whenever `progress` changes between construction and
        save() (see model_utils.fields.MonitorField.pre_save) - which just
        happened above, since process_status()/process_progress() moved
        progress from its constructor value to max_progress. That's correct
        for a live "just watched now" completion, but wrong for a fresh
        Completed track with an explicit historical end_date (e.g. picked
        via the "use release date" checkbox) - MonitorField has no way to
        know the difference, so it always stamps "now".

        Import paths don't hit this: they construct the instance with its
        final progress value already in the constructor kwargs (or bulk_create
        entirely, bypassing save()), so MonitorField never sees a change to
        override in the first place - see
        integrations.imports.helpers.backdate_media_instance for the same
        end_date-is-ground-truth rule applied there, and only step in this
        way when this save() is the one causing the change (the
        progress_changed_internally guard above) so an import/webhook path
        that deliberately picked a different progressed_at than end_date is
        never second-guessed.

        A plain queryset update() bypasses per-instance save()/MonitorField
        entirely, same approach sync_score_to_repeats already uses.
        """
        self.__class__.objects.filter(pk=self.pk).update(
            progressed_at=self.end_date,
        )
        self.progressed_at = self.end_date

    def reconcile_score_with_repeats(self):
        """Keep this row's score in step with its other repeats before saving.

        A fresh repeat saved without a score (a rewatch logged from the track
        modal or a media-server webhook) inherits the rating the item already
        has, so the rating stays one value per movie/show. Any explicit score
        change, including a scored fresh repeat, is pushed to every repeat.
        """
        if self.pk is None and self.score is None:
            self.score = (
                self.__class__.objects.filter(
                    user=self.user,
                    item=self.item,
                    score__isnull=False,
                )
                .values_list("score", flat=True)
                .first()
            )
        elif self.tracker.has_changed("score"):
            self.sync_score_to_repeats()

    def sync_score_to_repeats(self):
        """Propagate a score change to every repeat row of this user+item.

        Score is a rating of the movie/show itself, not of one specific
        watch-through - repeats are separate rows (one per rewatch) but must
        always agree on score, so editing it from any repeat updates them all.
        """
        self.__class__.objects.filter(user=self.user, item=self.item).update(
            score=self.score,
        )

    def create_user_message(self, message, level):
        """Create a persistent user notification."""
        message_context = str(self)
        if message_context and not message.startswith(message_context):
            message = f"{message_context} {message}"

        logger.info("Creating user message for %s: %s", self.user, message)

        UserMessage.objects.create(
            user=self.user,
            level=level,
            message=message,
        )

    def process_progress(self):
        """Update fields depending on the progress of the media."""
        if self.progress < 0:
            self.progress = 0
        elif self.status == Status.IN_PROGRESS.value:
            max_progress = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
            )["max_progress"]

            if max_progress:
                self.progress = min(self.progress, max_progress)

                if self.progress == max_progress:
                    self.status = Status.COMPLETED.value

                    now = timezone.now().replace(second=0, microsecond=0)
                    self.end_date = now

    def process_status(self):
        """Update fields depending on the status of the media."""
        if self.status == Status.COMPLETED.value:
            max_progress = providers.services.get_media_metadata(
                self.item.media_type,
                self.item.media_id,
                self.item.source,
            )["max_progress"]

            if max_progress:
                self.progress = max_progress

        self.item.fetch_releases(delay=True)

    @property
    def formatted_score(self):
        """Return as int if score is 10.0 or 0.0, otherwise show decimal."""
        if self.score is not None:
            max_score = 10
            min_score = 0
            if self.score in (max_score, min_score):
                return int(self.score)
            return self.score
        return None

    @property
    def formatted_progress(self):
        """Return the progress of the media in a formatted string."""
        return str(self.progress)

    def increase_progress(self):
        """Increase the progress of the media by one."""
        self.progress += 1
        self.save()
        logger.info("Incresed progress of %s to %s", self, self.progress)

    def decrease_progress(self):
        """Decrease the progress of the media by one."""
        self.progress -= 1
        self.save()
        logger.info("Decreased progress of %s to %s", self, self.progress)


class Manga(Media):
    """Model for manga."""

    tracker = FieldTracker()


class Anime(Media):
    """Model for anime."""

    tracker = FieldTracker()


class Movie(Media):
    """Model for movies."""

    tracker = FieldTracker()


class Game(Media):
    """Model for games."""

    tracker = FieldTracker()

    @property
    def formatted_progress(self):
        """Return progress in hours:minutes format."""
        return app.helpers.minutes_to_hhmm(self.progress)

    def increase_progress(self):
        """Increase the progress of the media by 30 minutes."""
        self.progress += 30
        self.save()
        logger.info("Changed playtime of %s to %s", self, self.formatted_progress)

    def decrease_progress(self):
        """Decrease the progress of the media by 30 minutes."""
        self.progress -= 30
        self.save()
        logger.info("Changed playtime of %s to %s", self, self.formatted_progress)


class Book(Media):
    """Model for books."""

    tracker = FieldTracker()


class Comic(Media):
    """Model for comics."""

    tracker = FieldTracker()


class BoardGame(Media):
    """Model for board games."""

    tracker = FieldTracker()
