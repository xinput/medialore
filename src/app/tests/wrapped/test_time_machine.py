"""Tests for the Wrapped time machine."""

from itertools import pairwise
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase

from app.wrapped.time_machine import MAX_YEARS, time_machine


def year_data(year, minutes=600, show=None, movie=None):
    """Return a minimal cached year dict."""
    return {
        "year": year,
        "by_type": {"tv": 1},
        "first": {"title": "x"},
        "hours": {"minutes": minutes} if minutes else None,
        "top_shows": (
            [{"item_id": show, "title": f"Show {show}", "image": "", "episodes": 4}]
            if show
            else []
        ),
        "top_movies": (
            [{"item_id": movie, "title": f"Movie {movie}", "image": "", "watches": 1}]
            if movie
            else []
        ),
    }


STORY = 2026
EMPTY = {"year": 0, "by_type": {}, "first": None, "hours": None, "top_shows": []}


class TimeMachineTests(SimpleTestCase):
    """time_machine() picks years, facts and order."""

    def run_tm(self, years, data, story=STORY):
        """Run time_machine over fake active years and year dicts."""
        user = get_user_model()(pk=1)
        story_data = data.get(story, year_data(story, 100))
        get_year = patch(
            "app.wrapped.time_machine.get_year",
            side_effect=lambda _user, y: story_data if y == story else data[y],
        ).start()
        self.addCleanup(patch.stopall)
        patch(
            "app.wrapped.time_machine.active_years",
            return_value=sorted([story, *years], reverse=True),
        ).start()
        return time_machine(user, story), get_year

    def test_caps_at_ten_newest_first(self):
        """12 past years give the 10 newest, newest first."""
        years = list(range(2014, 2026))
        result, _ = self.run_tm(years, {y: year_data(y) for y in years})

        self.assertEqual(len(result), MAX_YEARS)
        self.assertEqual([e["year"] for e in result], list(range(2025, 2015, -1)))

    def test_skips_empty_years(self):
        """A year whose data has no activity is left out."""
        data = {2025: year_data(2025), 2024: dict(EMPTY), 2023: year_data(2023)}
        result, _ = self.run_tm([2025, 2024, 2023], data)

        self.assertEqual([e["year"] for e in result], [2025, 2023])

    def test_get_year_called_once_per_year_in_order(self):
        """Years are built one by one, newest first."""
        years = [2025, 2024, 2023]
        _, get_year = self.run_tm(years, {y: year_data(y) for y in years})

        past = [c.args[1] for c in get_year.call_args_list if c.args[1] != STORY]
        self.assertEqual(past, [2025, 2024, 2023])

    def test_neighbour_kinds_differ(self):
        """The same non-hours kind is never used twice in a row."""
        years = [2025, 2024, 2023, 2022]
        data = {y: year_data(y, 100 * (y - 2000), show=1) for y in years}
        story = year_data(2026, 10, show=1)
        story["top_shows"][0]["episodes"] = 3
        data[2026] = story
        result, _ = self.run_tm(years, data)

        kinds = [e["fact"]["kind"] for e in result]
        self.assertEqual(len(kinds), 4)
        for newer, older in pairwise(kinds):
            if newer != "hours":
                self.assertNotEqual(newer, older)

    def test_still_watching(self):
        """The year's top show watched in the story year gives still_watching."""
        story = year_data(2026, 10, show=7)
        story["top_shows"][0]["episodes"] = 9
        result, _ = self.run_tm(
            [2025],
            {2025: year_data(2025, show=7), 2026: story},
        )

        fact = result[0]["fact"]
        self.assertEqual(fact["kind"], "still_watching")
        self.assertEqual(fact["episodes"], 9)

    def test_rewatched_in_intermediate_year(self):
        """A top movie watched again in a later year gives rewatched."""
        data = {
            2024: year_data(2024, 100, movie=5),
            2025: year_data(2025, 900, movie=5),
        }
        result, _ = self.run_tm([2025, 2024], data)

        fact = result[1]["fact"]
        self.assertEqual(fact["kind"], "rewatched")
        self.assertEqual(fact["year"], 2025)

    def test_big_year(self):
        """The year with the most hours of all gets big_year."""
        data = {2025: year_data(2025, 100), 2024: year_data(2024, 5000)}
        result, _ = self.run_tm([2025, 2024], data)

        self.assertEqual(result[1]["fact"]["kind"], "big_year")
        self.assertEqual(result[0]["fact"]["kind"], "hours")

    def test_story_year_counts_for_big_year(self):
        """A story year with more hours than a past year blocks big_year."""
        data = {2025: year_data(2025, 100), 2026: year_data(2026, 9000)}
        result, _ = self.run_tm([2025], data)

        self.assertEqual(result[0]["fact"]["kind"], "hours")

    def test_hours_fallback_may_repeat(self):
        """The hours fact repeats when nothing else applies."""
        years = [2025, 2024, 2023]
        data = {2025: year_data(2025, 300), 2024: year_data(2024, 200)}
        data[2023] = year_data(2023, 100)
        data[2026] = year_data(2026, 9000)
        result, _ = self.run_tm(years, data)

        self.assertEqual([e["fact"]["kind"] for e in result], ["hours"] * 3)

    def test_no_past_years(self):
        """Only the story year active gives an empty list."""
        result, _ = self.run_tm([], {})

        self.assertEqual(result, [])
