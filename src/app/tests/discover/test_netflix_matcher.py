"""Tests for the Netflix title matcher."""

from datetime import date
from unittest.mock import patch

from django.test import TestCase

from app.discover.netflix import NetflixRow, match_title, normalise_title
from app.models import NetflixTop10Entry


def _row(title="Wednesday", category="tv"):
    return NetflixRow(
        week=date(2026, 11, 23),
        country="US",
        category=category,
        rank=1,
        show_title=title,
        season_title="",
    )


def _result(media_id, title, media_type="tv"):
    return {
        "media_id": media_id,
        "source": "tmdb",
        "media_type": media_type,
        "title": title,
        "image": "",
    }


def _response(*results):
    return {
        "page": 1,
        "total_results": len(results),
        "total_pages": 1,
        "results": list(results),
    }


class NormaliseTitleTests(TestCase):
    """normalise_title behaviour."""

    def test_strips_case_diacritics_punctuation_whitespace(self):
        """Normalisation folds case, accents, punctuation and spaces."""
        self.assertEqual(normalise_title("  Élite:  The   Show! "), "elite the show")


@patch("app.discover.netflix.tmdb.search")
class MatchTitleTests(TestCase):
    """match_title behaviour."""

    def test_prefers_exact_normalised_match(self, search):
        """Exact normalised title beats search order."""
        search.return_value = _response(
            _result(1, "Wednesday Addams"),
            _result(2, "Wednesday"),
        )
        self.assertEqual(match_title(_row("Wednesday")), ("2", "tv"))

    def test_falls_back_to_first_result(self, search):
        """Without an exact match the first result wins."""
        search.return_value = _response(_result(7, "Other"), _result(8, "Another"))
        self.assertEqual(match_title(_row("Wednesday")), ("7", "tv"))

    def test_tv_strips_season_suffix(self, search):
        """TV retries without the season suffix."""
        search.side_effect = [_response(), _response(_result(5, "Squid Game"))]
        result = match_title(_row("Squid Game: Season 2"))
        self.assertEqual(result, ("5", "tv"))
        self.assertEqual(search.call_args_list[1].args[1], "Squid Game")

    def test_reuses_previous_weeks_match(self, search):
        """A stored earlier match skips the search."""
        NetflixTop10Entry.objects.create(
            week=date(2026, 11, 16),
            country="GB",
            category="tv",
            rank=3,
            show_title="Wednesday!",
            tmdb_id="119051",
            media_type="tv",
        )
        self.assertEqual(match_title(_row("Wednesday")), ("119051", "tv"))
        search.assert_not_called()

    def test_no_results_returns_none(self, search):
        """No results gives None."""
        search.return_value = _response()
        self.assertIsNone(match_title(_row("Nothing")))

    def test_film_searches_movie(self, search):
        """Films search the TMDB movie endpoint."""
        search.return_value = _response(_result(9, "Glass Onion", "movie"))
        self.assertEqual(
            match_title(_row("Glass Onion", "film")),
            ("9", "movie"),
        )
        self.assertEqual(search.call_args.args[0], "movie")
