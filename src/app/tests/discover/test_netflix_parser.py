"""Tests for the Netflix top 10 TSV parser."""

from datetime import date
from pathlib import Path

from django.test import TestCase

from app.discover.netflix import NetflixFormatError, parse_latest_week

FIXTURE = Path(__file__).parent / "fixtures" / "netflix_sample.tsv"


def _lines():
    return FIXTURE.read_text(encoding="utf-8").splitlines()


class ParseLatestWeekTests(TestCase):
    """parse_latest_week behaviour."""

    def test_keeps_only_latest_week(self):
        """Only rows of the newest week remain."""
        rows = parse_latest_week(_lines(), {"DE", "US"})
        self.assertTrue(rows)
        self.assertTrue(all(r.week == date(2026, 11, 22) for r in rows))

    def test_filters_countries(self):
        """Only requested countries remain."""
        rows = parse_latest_week(_lines(), {"DE"})
        self.assertTrue(rows)
        self.assertTrue(all(r.country == "DE" for r in rows))

    def test_maps_category_and_na(self):
        """Categories map and N/A becomes empty."""
        rows = parse_latest_week(_lines(), {"DE"})
        film = next(r for r in rows if r.category == "film")
        tv = next(r for r in rows if r.category == "tv")
        self.assertEqual(film.season_title, "")
        self.assertEqual(tv.season_title, "Show DE 1: Season 1")
        self.assertEqual({r.category for r in rows}, {"film", "tv"})

    def test_bad_header_raises(self):
        """Non-TSV input raises."""
        with self.assertRaises(NetflixFormatError):
            parse_latest_week(["<html>"], {"DE"})

    def test_latest_week_is_global(self):
        """Newest week is global, not per country."""
        lines = _lines()
        # SE has no row in the newest week, which exists for other countries.
        self.assertEqual(parse_latest_week(lines, {"SE"}), [])
