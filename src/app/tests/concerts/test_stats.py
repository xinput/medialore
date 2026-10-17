"""Tests for concert statistics."""

import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.concerts.stats import concert_stats
from app.models import Concert, Status
from app.tests.concerts.test_sync import make_event


def song(name, *, tape=False):
    """Return a stored song."""
    return {"name": name, "cover": None, "with": None, "tape": tape, "info": ""}


def setlist(*songs):
    """Return a stored setlist with one set."""
    return {"sets": [{"name": "", "encore": 0, "songs": list(songs)}]}


class ConcertStats(TestCase):
    """concert_stats figures."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.counter = 0

    def concert(self, day, status=Status.COMPLETED.value, **fields):
        """Create a concert for the user."""
        self.counter += 1
        event = make_event(media_id=str(self.counter), date=day, **fields)
        Concert.objects.create(item=event.item, user=self.user, status=status)
        return event

    def test_none_without_concerts(self):
        """No concerts: no section."""
        self.assertIsNone(concert_stats(self.user, None, None))

    def test_counts_only_completed_in_range(self):
        """Completed concerts in the range only."""
        self.concert(datetime.date(2023, 5, 1))
        self.concert(datetime.date(2024, 5, 1))
        self.concert(datetime.date(2024, 6, 1), status=Status.PLANNING.value)
        self.concert(datetime.date(2019, 5, 1))
        stats = concert_stats(
            self.user, datetime.date(2023, 1, 1), datetime.date(2024, 12, 31)
        )
        self.assertEqual(stats["count"], 2)
        self.assertEqual(
            stats["per_year"], [{"year": 2023, "count": 1}, {"year": 2024, "count": 1}]
        )

    def test_accepts_aware_datetimes(self):
        """The statistics view passes aware datetimes."""
        self.concert(datetime.date(2024, 5, 1))
        start = datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC)
        end = datetime.datetime(2024, 12, 31, 23, 59, tzinfo=datetime.UTC)
        self.assertEqual(concert_stats(self.user, start, end)["count"], 1)

    def test_top_artists_strip_dated_keys(self):
        """An act on two festival days counts once per concert."""
        self.concert(
            datetime.date(2024, 6, 7),
            setlists={
                "Green Day": setlist(song("A")),
                "Green Day · 2024-06-08": setlist(song("B")),
            },
        )
        self.concert(
            datetime.date(2024, 7, 1), setlists={"Green Day": setlist(song("A"))}
        )
        stats = concert_stats(self.user, None, None)
        self.assertEqual(stats["top_artists"][0], {"name": "Green Day", "count": 2})

    def test_artists_fallback_without_setlists(self):
        """Without setlists the lineup counts."""
        self.concert(datetime.date(2024, 5, 1))
        stats = concert_stats(self.user, None, None)
        self.assertEqual(stats["top_artists"], [{"name": "KoRn", "count": 1}])

    def test_top_venues_and_cities(self):
        """Venues and cities are counted per concert."""
        self.concert(datetime.date(2024, 5, 1), venue_name="Palladium", city="Cologne")
        self.concert(datetime.date(2024, 6, 1), venue_name="Palladium", city="Cologne")
        self.concert(datetime.date(2024, 7, 1), venue_name="FZW", city="Dortmund")
        stats = concert_stats(self.user, None, None)
        self.assertEqual(stats["top_venues"][0], {"name": "Palladium", "count": 2})
        self.assertEqual(
            stats["top_cities"],
            [{"name": "Cologne", "count": 2}, {"name": "Dortmund", "count": 1}],
        )

    def test_venue_spellings_merge(self):
        """A venue with the city in its name counts as the same venue."""
        self.concert(datetime.date(2024, 5, 1), venue_name="E-Werk", city="Köln")
        self.concert(datetime.date(2024, 6, 1), venue_name="E-Werk Köln", city="Köln")
        self.concert(
            datetime.date(2024, 7, 1), venue_name="E-Werk, Cologne", city="Cologne"
        )
        self.concert(datetime.date(2024, 8, 1), venue_name="E-Werk", city="Erlangen")
        stats = concert_stats(self.user, None, None)
        self.assertEqual(
            stats["top_venues"],
            [
                {"name": "E-Werk (Köln)", "count": 3},
                {"name": "E-Werk (Erlangen)", "count": 1},
            ],
        )

    def test_songs_skip_tapes_and_empty(self):
        """Tapes and empty names are not heard songs."""
        self.concert(
            datetime.date(2024, 5, 1),
            setlists={
                "KoRn": setlist(
                    song("Blind"),
                    song("Intro", tape=True),
                    song(""),
                    song("Freak on a Leash"),
                )
            },
        )
        self.concert(
            datetime.date(2024, 6, 1), setlists={"KoRn": setlist(song("Blind"))}
        )
        stats = concert_stats(self.user, None, None)
        self.assertEqual(stats["songs_total"], 3)
        self.assertEqual(
            stats["top_songs"][0], {"song": "Blind", "artist": "KoRn", "count": 2}
        )
        self.assertNotIn("Intro", [s["song"] for s in stats["top_songs"]])

    def test_all_time_range(self):
        """No bounds: everything."""
        self.concert(datetime.date(2019, 5, 1))
        self.assertEqual(concert_stats(self.user, None, None)["count"], 1)


class StatisticsPage(TestCase):
    """Concerts section on the statistics page."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def add(self, day):
        """Add a completed concert."""
        event = make_event(date=day, setlists={"KoRn": setlist(song("Blind"))})
        Concert.objects.create(
            item=event.item, user=self.user, status=Status.COMPLETED.value
        )

    def test_statistics_page_shows_concerts(self):
        """Section with artist and songs total."""
        self.add(timezone.localdate() - datetime.timedelta(days=30))
        response = self.client.get(reverse("statistics"))
        self.assertContains(response, "Concerts")
        self.assertContains(response, "KoRn")
        self.assertContains(response, "songs heard live")

    def test_statistics_page_hides_section_without_concerts(self):
        """No concerts: no section."""
        response = self.client.get(reverse("statistics"))
        self.assertNotContains(response, "songs heard live")

    def test_statistics_range_all(self):
        """The all-time range includes old concerts."""
        self.add(datetime.date(2019, 5, 1))
        response = self.client.get(
            reverse("statistics"), {"start-date": "all", "end-date": "all"}
        )
        self.assertContains(response, "songs heard live")
