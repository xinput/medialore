"""Tests for sorting the concert library by end date."""

import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import (
    BasicMedia,
    Concert,
    ConcertEvent,
    Item,
    MediaTypes,
    Sources,
    Status,
)
from users.models import MediaStatusChoices


class ConcertEndDateSort(TestCase):
    """Upcoming concerts come first, soonest first; then past ones, newest first."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        today = timezone.localdate()
        self.add("past_old", today - datetime.timedelta(days=400), Status.COMPLETED)
        self.add("next_year", today + datetime.timedelta(days=300), Status.PLANNING)
        self.add("past_new", today - datetime.timedelta(days=10), Status.COMPLETED)
        self.add("next_week", today + datetime.timedelta(days=7), Status.PLANNING)
        self.add(
            "festival_now",
            today - datetime.timedelta(days=1),
            Status.PLANNING,
            end=today + datetime.timedelta(days=1),
        )

    def add(self, title, day, status, end=None):
        """Track a concert on the given day."""
        item = Item.objects.create(
            media_id=title,
            source=Sources.EVENTIM.value,
            media_type=MediaTypes.CONCERT.value,
            title=title,
            image="",
        )
        event = ConcertEvent.objects.create(
            item=item, date=day, end_date=end, venue_name="Hall", city="Köln"
        )
        Concert.objects.create(
            item=item,
            user=self.user,
            status=status.value,
            end_date=event.starts_at() if status == Status.COMPLETED else None,
        )

    def test_upcoming_first(self):
        """Running and future events lead, then the past ones."""
        media = BasicMedia.objects.get_media_list(
            self.user,
            MediaTypes.CONCERT.value,
            MediaStatusChoices.ALL,
            "end_date",
        )
        self.assertEqual(
            [m.item.title for m in media],
            ["festival_now", "next_week", "next_year", "past_new", "past_old"],
        )
