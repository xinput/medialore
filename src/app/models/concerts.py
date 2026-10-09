"""Snapshot of a concert's event data, kept after the provider drops it."""

import datetime
import zoneinfo

from django.conf import settings
from django.db import models

from app.models.items import Item

# Start time assumed for events whose provider gives only a date.
DEFAULT_START = datetime.time(20, 0)


class ConcertEvent(models.Model):
    """Event data of a concert item, shared by every user who tracks it."""

    item = models.OneToOneField(
        Item,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="concert_event",
    )
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_festival = models.BooleanField(default=False)
    hidden_venues = models.JSONField(default=list, blank=True)
    venue_name = models.TextField()
    city = models.TextField()
    country = models.CharField(max_length=2, blank=True, default="")
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    setlistfm_venue_id = models.CharField(max_length=16, blank=True, default="")
    artists = models.JSONField(default=list, blank=True)
    tour_name = models.TextField(blank=True, default="")
    ticket_url = models.URLField(blank=True, default="")
    poster = models.CharField(max_length=64, blank=True, default="")
    poster_source_url = models.URLField(blank=True, default="")
    # Set once the web/artist poster search ran, so it is not repeated nightly
    poster_searched_at = models.DateTimeField(null=True, blank=True)
    eventim_listed = models.BooleanField(default=True)
    info = models.TextField(blank=True, default="")
    setlists = models.JSONField(default=dict, blank=True)
    setlists_checked_at = models.DateTimeField(null=True, blank=True)
    setlists_last_updated = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        """Return the event's title and date."""
        return f"{self.item.title} ({self.date})"

    def starts_at(self):
        """Return the aware start datetime, 20:00 local when the time is unknown."""
        return datetime.datetime.combine(
            self.date,
            self.time or DEFAULT_START,
            tzinfo=zoneinfo.ZoneInfo(settings.TIME_ZONE),
        )
