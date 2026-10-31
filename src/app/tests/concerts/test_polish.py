"""Tests for the concert polish fixes."""

import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import Concert, Item, MediaTypes, Movie, Sources, Status
from app.providers import eventim, services
from app.tests.concerts.test_eventim import fixture, product
from app.tests.concerts.test_snapshot import eventim_metadata
from app.tests.concerts.test_sync import make_event


def details_url(item, title="x"):
    """Return the detail page URL of an item."""
    return reverse(
        "media_details",
        kwargs={
            "source": item.source,
            "media_type": "concert",
            "media_id": item.media_id,
            "title": title,
        },
    )


class EventimProductCache(TestCase):
    """Fix 1: tracking an Eventim show after the search cache expired."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def test_product_cache_lasts_30_days(self):
        """Search keeps each product for 30 days."""
        with (
            patch.object(services, "api_request", return_value=fixture("korn")),
            patch.object(eventim.cache, "set", wraps=eventim.cache.set) as cache_set,
        ):
            eventim.search("Korn", 1)
        product_calls = [
            c
            for c in cache_set.call_args_list
            if c.args[0].startswith("eventim_product_")
        ]
        self.assertTrue(product_calls)
        for call in product_calls:
            self.assertEqual(call.kwargs.get("timeout"), 60 * 60 * 24 * 30)

    def test_details_refinds_product_by_title(self):
        """An expired product is found again through the title in the URL."""
        with patch.object(
            eventim, "find_product", return_value=eventim_metadata()
        ) as find:
            item = Item(media_id="22147185", source=Sources.EVENTIM.value)
            response = self.client.get(details_url(item, "korn-euro-tour-2026"))
        self.assertEqual(response.status_code, 200)
        find.assert_called_once_with("22147185", "korn euro tour 2026")
        self.assertIsNotNone(eventim.product("22147185"))


@override_settings(CONCERTS_RETIRED=False)
class ConcertPagesPolish(TestCase):
    """Fixes 2-5: date format, progress, home header, rail subtitles."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def test_date_line_uses_user_format(self):
        """The date line follows the user's date format, weekday kept."""
        self.user.date_format = "d/m/Y"
        self.user.save()
        event = make_event(date=dt.date(2024, 7, 31))
        self.assertContains(self.client.get(details_url(event.item)), "Wed, 31/07/2024")

    def test_no_progress_for_concerts(self):
        """Concerts have no progress line."""
        event = make_event(date=dt.date(2024, 7, 31))
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.COMPLETED.value
        )
        self.assertNotContains(self.client.get(details_url(event.item)), "Progress:")

    def test_header_counts_concerts(self):
        """Planned count includes concerts."""
        event = make_event(date=timezone.localdate() + dt.timedelta(days=5))
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )
        movie = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="",
        )
        Movie.objects.create(item=movie, user=self.user, status=Status.PLANNING.value)
        self.assertContains(self.client.get(reverse("home")), "2 planned")

    def test_rail_card_shows_date_badge_and_city(self):
        """The date is a badge on the poster; the line below shows the city."""
        day = timezone.localdate() + dt.timedelta(days=12)
        event = make_event(date=day, city="Berlin")
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )
        response = self.client.get(reverse("home"))
        badge = f'<span class="tabular">{day.day} {day:%b}</span>'
        self.assertContains(response, badge, html=True)
        self.assertContains(response, f'title="{day:%a}, {day.isoformat()}"')
        self.assertNotContains(response, f"{day.isoformat()} · Berlin")
        self.assertContains(response, "Berlin")

    def test_rail_card_without_city_keeps_the_date_line(self):
        """No city: the line below the title still says something useful."""
        day = timezone.localdate() + dt.timedelta(days=12)
        event = make_event(date=day, city="")
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )
        response = self.client.get(reverse("home"))
        # once in the badge tooltip, once under the title
        self.assertContains(response, f"{day:%a}, {day.isoformat()}", count=2)

    def test_rail_card_title_wraps(self):
        """Concert names wrap instead of being cut off."""
        event = make_event(date=timezone.localdate() + dt.timedelta(days=3))
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )
        response = self.client.get(reverse("home"))
        self.assertContains(response, "block break-words text-[13px]")


class FestivalLineup(TestCase):
    """Fix 6: the festival name is not a lineup act."""

    def festival(self, **overrides):
        """Return a festival Eventim product."""
        raw = product(
            name="FESTIVAL TICKET - Rock am Ring 2027",
            attractions=[
                {"name": "Rock am Ring"},
                {"name": "The Prodigy"},
                {"name": "Faith No More"},
            ],
        )
        raw["typeAttributes"]["liveEntertainment"]["startDate"] = (
            "2027-06-04T11:59:00+02:00"
        )
        raw["typeAttributes"]["liveEntertainment"]["endDate"] = (
            "2027-06-06T23:00:00+02:00"
        )
        raw.update(overrides)
        return raw

    def test_festival_name_dropped(self):
        """Festival products list only the acts, none as headliner."""
        artists = eventim.normalize(self.festival())["concert"]["artists"]
        self.assertEqual([a["name"] for a in artists], ["The Prodigy", "Faith No More"])
        self.assertFalse(any(a["headliner"] for a in artists))

    def test_tour_named_after_act_keeps_act(self):
        """A multi-day run named after the act keeps the act."""
        raw = self.festival(
            name="koRn - EURO TOUR 2026",
            attractions=[{"name": "KoRn"}, {"name": "Architects"}],
        )
        artists = eventim.normalize(raw)["concert"]["artists"]
        self.assertEqual([a["name"] for a in artists], ["KoRn", "Architects"])

    def test_festival_name_only_attraction_kept(self):
        """Without other acts the festival name stays."""
        raw = self.festival(attractions=[{"name": "Rock am Ring"}])
        artists = eventim.normalize(raw)["concert"]["artists"]
        self.assertEqual([a["name"] for a in artists], ["Rock am Ring"])


@override_settings(CONCERTS_RETIRED=False)
class AttendanceCardFormat(TestCase):
    """The "Did you go?" card uses the user's date format too."""

    def test_card_date_format(self):
        """Past Planning concert date follows the user's format."""
        user = get_user_model().objects.create_user(
            username="a",
            password="x",  # noqa: S106
            date_format="d/m/Y",
        )
        self.client.force_login(user)
        event = make_event(date=dt.date(2024, 7, 31))
        Concert.objects.create(item=event.item, user=user, status=Status.PLANNING.value)
        self.assertContains(self.client.get(reverse("home")), "Wed, 31/07/2024")
