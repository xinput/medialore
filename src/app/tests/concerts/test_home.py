"""Tests for concerts on the home page."""

import datetime as dt

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import Concert, Item, MediaTypes, Movie, Sources, Status
from app.tests.concerts.test_sync import make_event


def day(offset):
    """Return today plus offset days."""
    return timezone.localdate() + dt.timedelta(days=offset)


@override_settings(CONCERTS_RETIRED=False)
class HomeConcerts(TestCase):
    """Upcoming concerts rail."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def concert(self, media_id, offset, title):
        """Create a Planning concert."""
        event = make_event(media_id=media_id, date=day(offset))
        event.item.title = title
        event.item.save()
        return Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )

    def sections(self):
        """Return the home sections by key."""
        response = self.client.get(reverse("home"))
        return {s["key"]: s for s in response.context["home_sections"]}, response

    def test_rail_lists_upcoming_by_date(self):
        """Upcoming only, soonest first."""
        self.concert("1", 30, "Later show")
        self.concert("2", 5, "Soon show")
        self.concert("3", -10, "Past show")
        sections, response = self.sections()
        rail = sections["upcoming_concerts"]
        self.assertEqual(
            [m.item.title for m in rail["media_list"]["items"]],
            ["Soon show", "Later show"],
        )
        self.assertEqual(rail["count"], 2)
        self.assertContains(response, "Upcoming concerts")
        self.assertContains(response, reverse("medialist", args=["a", "concert"]))

    def test_planning_section_has_no_concerts(self):
        """Concerts are not repeated in Planning."""
        self.concert("1", 5, "Soon show")
        movie = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="",
        )
        Movie.objects.create(item=movie, user=self.user, status=Status.PLANNING.value)
        sections, _ = self.sections()
        titles = [
            m.item.title for m in sections[Status.PLANNING.value]["media_list"]["items"]
        ]
        self.assertEqual(titles, ["The Matrix"])

    def test_no_rail_without_concerts(self):
        """No upcoming concerts, no rail."""
        sections, response = self.sections()
        self.assertNotIn("upcoming_concerts", sections)
        self.assertNotContains(response, "Upcoming concerts")
