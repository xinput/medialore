"""Tests for Wrapped year totals."""

import datetime as dt
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from app.models import Item, MediaTypes, Movie, Sources, Status
from app.wrapped import totals
from app.wrapped.activities import Activity
from app.wrapped.build import WRAPPED_DATA_VERSION, build_year

BERLIN = ZoneInfo("Europe/Berlin")
_ids = iter(range(1, 100000))


class FakeItem:
    """Hashable stand-in for an Item."""

    def __init__(self, **fields):
        """Store the given fields as attributes."""
        self.__dict__.update(fields)


def item(title="T", genres=(), year=None, runtime=None):
    """Return a simple stand-in for an Item."""
    return FakeItem(
        title=title,
        image="img",
        genres=list(genres),
        release_year=year,
        runtime_minutes=runtime,
    )


def act(
    kind="movie",
    *,
    minutes=None,
    it=None,
    parent=None,
    finished=False,
    at=None,
    pk=None,
    units=1,
    timed=True,
):
    """Build an Activity without the database."""
    return Activity(
        kind=kind,
        at=at or dt.datetime(2026, 3, 1, 20, 0, tzinfo=BERLIN),
        item=it or item(),
        parent_item=parent,
        minutes=minutes,
        units=units,
        timed=timed,
        media_type=kind,
        media_pk=pk or next(_ids),
        finished=finished,
    )


class HoursTests(SimpleTestCase):
    """hours() totals and coverage."""

    def test_hours_hidden_under_60_minutes(self):
        """Under an hour in total there is no hours slide."""
        self.assertIsNone(totals.hours([act(minutes=59)]))
        self.assertIsNotNone(totals.hours([act(minutes=60)]))

    def test_hours_at_least_when_coverage_low(self):
        """7 of 10 watches with a runtime gives coverage 0.7 and at_least."""
        acts = [act("episode", minutes=60) for _ in range(7)]
        acts += [act("episode", minutes=None) for _ in range(3)]
        result = totals.hours(acts)
        self.assertEqual(result["coverage"], 0.7)
        self.assertTrue(result["at_least"])
        self.assertEqual(result["minutes"], 420)

    def test_hours_split_watching_playing(self):
        """Watching and playing minutes are split; markers skip coverage."""
        acts = [
            act("movie", minutes=100),
            act("game", minutes=50),
            act("game", finished=True, units=0),
        ]
        result = totals.hours(acts)
        self.assertEqual(result["watching"], 100)
        self.assertEqual(result["playing"], 50)
        self.assertEqual(result["minutes"], 150)
        self.assertEqual(result["coverage"], 1.0)
        self.assertFalse(result["at_least"])


class GenreEraTests(SimpleTestCase):
    """genres() and era()."""

    def test_genre_weight_split_evenly(self):
        """Minutes split evenly across an item's genres."""
        acts = [
            act(minutes=60, it=item(genres=["A", "B"])),
            act(minutes=60, it=item(genres=["A"])),
        ]
        result = totals.genres(acts)
        shares = {g["name"]: g["share"] for g in result["top"]}
        self.assertEqual(shares, {"A": 0.75, "B": 0.25})
        self.assertEqual(result["distinct"], 2)

    def test_genres_from_show_item_for_episodes(self):
        """Episodes without genres use the show's genres."""
        show = item(genres=["Drama"], year=1999)
        acts = [act("episode", minutes=40, it=item(), parent=show)]
        self.assertEqual(totals.genres(acts)["top"][0]["name"], "Drama")
        self.assertEqual(totals.era(acts)["average_year"], 1999)

    def test_genres_hidden_below_half_coverage(self):
        """Fewer than half the activities with genres hides the slide."""
        acts = [act(it=item(genres=["A"])), act(), act()]
        self.assertIsNone(totals.genres(acts))
        self.assertIsNone(totals.era(acts))

    def test_era_weighted_average_and_decades(self):
        """Average year and decades are weighted by minutes."""
        acts = [
            act(minutes=100, it=item(year=1995)),
            act(minutes=100, it=item(year=2005)),
            act(minutes=200, it=item(year=2015)),
        ]
        result = totals.era(acts)
        self.assertEqual(result["average_year"], 2008)
        self.assertEqual(
            result["decades"],
            [
                {"label": "1990s", "share": 0.25},
                {"label": "2000s", "share": 0.25},
                {"label": "2010s", "share": 0.5},
            ],
        )

    def test_manual_item_counts_without_minutes(self):
        """Items with no minutes weigh 1, count by type, lower coverage."""
        acts = [
            act("movie", minutes=None, it=item(genres=["A"])),
            act("comic", finished=True),
        ]
        self.assertEqual(totals.by_type(acts), {"movies": 1, "comics": 1})
        self.assertIsNone(totals.hours(acts))
        self.assertEqual(totals.genres(acts)["top"][0]["share"], 1.0)

    def test_finish_markers_not_double_counted(self):
        """Book finish markers add no weight and count as books."""
        it = item(genres=["A"])
        acts = [
            act("book", it=it, units=30),
            act("book", it=it, finished=True, units=0),
        ]
        self.assertEqual(totals.by_type(acts), {"books": 1})
        self.assertEqual(totals.genres(acts)["top"][0]["share"], 1.0)


class ByTypeFirstTests(SimpleTestCase):
    """by_type() and first()."""

    def test_by_type_counts(self):
        """Distinct shows, anime and games; zero keys omitted."""
        show = item()
        acts = [
            act("episode", parent=show),
            act("episode", parent=show),
            act("anime", pk=1),
            act("anime", pk=1),
            act("game", pk=2),
            act("game", pk=2, finished=True, units=0),
        ]
        self.assertEqual(
            totals.by_type(acts),
            {"episodes": 2, "shows": 1, "anime": 1, "games": 1},
        )

    def test_first_is_earliest_including_markers(self):
        """first() takes the earliest activity, markers included."""
        early = dt.datetime(2026, 1, 2, 9, 5, tzinfo=BERLIN)
        acts = [
            act(it=item("Late")),
            act("book", it=item("Early"), finished=True, at=early, units=0),
        ]
        result = totals.first(acts)
        self.assertEqual(result["title"], "Early")
        self.assertEqual(result["local"], "2026-01-02 09:05")
        self.assertTrue(result["timed"])
        self.assertIsNone(totals.first([]))

    def test_first_untimed(self):
        """A date-only first activity is marked untimed."""
        result = totals.first([act(timed=False)])
        self.assertFalse(result["timed"])


@override_settings(TIME_ZONE="Europe/Berlin")
class BuildYearTests(TestCase):
    """build_year() against the database."""

    def setUp(self):
        """Create a user and block network hooks."""
        self.user = get_user_model().objects.create_user(username="w")
        patch("app.providers.services.get_media_metadata").start().return_value = {
            "max_progress": None,
        }
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.n = 0

    def _movie(self, at, runtime):
        self.n += 1
        it = Item.objects.create(
            media_id=str(self.n),
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"M{self.n}",
            runtime_minutes=runtime,
        )
        return Movie.objects.create(
            user=self.user,
            item=it,
            status=Status.COMPLETED.value,
            end_date=at,
        )

    def test_previous_year_minutes(self):
        """A partial year compares against the same span last year."""
        now = dt.datetime(2026, 6, 1, 12, tzinfo=BERLIN)
        self._movie(dt.datetime(2026, 2, 1, 20, tzinfo=BERLIN), 100)
        self._movie(dt.datetime(2025, 3, 1, 20, tzinfo=BERLIN), 90)
        self._movie(dt.datetime(2025, 9, 1, 20, tzinfo=BERLIN), 500)
        data = build_year(self.user, 2026, now=now)
        self.assertEqual(data["version"], WRAPPED_DATA_VERSION)
        self.assertTrue(data["partial"])
        self.assertEqual(data["previous_year_minutes"], 90)
        self.assertEqual(data["hours"]["minutes"], 100)

    def test_previous_year_minutes_none_when_empty(self):
        """No activity last year gives None."""
        now = dt.datetime(2026, 6, 1, 12, tzinfo=BERLIN)
        self._movie(dt.datetime(2026, 2, 1, 20, tzinfo=BERLIN), 100)
        self.assertIsNone(build_year(self.user, 2026, now=now)["previous_year_minutes"])
