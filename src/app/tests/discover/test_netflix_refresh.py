"""Tests for the Netflix top 10 refresh task and command."""

from datetime import date, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

import requests
from django.core.management import call_command
from django.test import TestCase

from app import tasks
from app.discover import netflix
from app.models import NetflixTop10Entry, Sources
from app.providers.services import ProviderAPIError
from users.models import User

HEADER = (
    "country_name\tcountry_iso2\tweek\tcategory\tweekly_rank\t"
    "show_title\tseason_title\tcumulative_weeks_in_top_10"
)


def _line(iso2, week, category, rank, title, season="N/A"):  # noqa: PLR0917
    return f"Name\t{iso2}\t{week}\t{category}\t{rank}\t{title}\t{season}\t1"


def _response(lines=None, error=None):
    response = MagicMock()
    response.__enter__.return_value = response
    if error:
        response.raise_for_status.side_effect = error
    response.iter_lines.return_value = iter(lines or [])
    return response


def _tsv(*body):
    return [HEADER, *body]


def _make_user(name, region):
    return User.objects.create_user(
        username=name,
        password="12345",  # noqa: S106
        watch_provider_region=region,
    )


def _stored(week, country="DE", category="tv", rank=1, title="Old"):
    return NetflixTop10Entry.objects.create(
        week=week,
        country=country,
        category=category,
        rank=rank,
        show_title=title,
    )


class RefreshTests(TestCase):
    """Behaviour of netflix.refresh."""

    def setUp(self):
        """Stub title matching."""
        patcher = patch.object(netflix, "match_title", return_value=("1", "tv"))
        self.match = patcher.start()
        self.addCleanup(patcher.stop)

    def _get(self, response):
        return patch("app.discover.netflix.requests.get", return_value=response)

    def test_countries_in_use_excludes_unset(self):
        """Countries in use excludes unset."""
        _make_user("a", "de")
        _make_user("b", "UNSET")
        self.assertEqual(netflix.countries_in_use(), {"DE"})

    def test_refresh_writes_latest_week_for_countries_in_use(self):
        """Refresh writes latest week for countries in use."""
        _make_user("a", "DE")
        _make_user("b", "UNSET")
        lines = _tsv(
            _line("DE", "2026-11-23", "TV", 1, "Show"),
            _line("DE", "2026-11-23", "Films", 1, "Movie"),
            _line("US", "2026-11-23", "TV", 1, "Other"),
            _line("DE", "2026-11-16", "TV", 1, "Older"),
        )
        with self._get(_response(lines)):
            written = netflix.refresh()
        self.assertEqual(written, 2)
        self.assertEqual(
            set(NetflixTop10Entry.objects.values_list("country", flat=True)),
            {"DE"},
        )

    def test_refresh_decodes_bom(self):
        """Refresh decodes bom."""
        response = _response(_tsv(_line("DE", "2026-11-23", "TV", 1, "Show")))
        with self._get(response):
            netflix.refresh({"DE"})
        self.assertEqual(response.encoding, "utf-8-sig")

    def test_refresh_empty_countries_does_not_download(self):
        """Refresh empty countries does not download."""
        with patch("app.discover.netflix.requests.get") as get:
            self.assertEqual(netflix.refresh(set()), 0)
        get.assert_not_called()

    def test_refresh_is_idempotent(self):
        """Refresh is idempotent."""
        lines = _tsv(_line("DE", "2026-11-23", "TV", 1, "Show"))
        with self._get(_response(lines)):
            self.assertEqual(netflix.refresh({"DE"}), 1)
        with self._get(_response(list(lines))):
            self.assertEqual(netflix.refresh({"DE"}), 0)
        self.assertEqual(NetflixTop10Entry.objects.count(), 1)

    def test_refresh_keeps_rows_on_http_error(self):
        """Refresh keeps rows on http error."""
        _stored(date(2026, 11, 16))
        response = _response(error=requests.HTTPError("503"))
        with self._get(response), self.assertLogs(netflix.logger, "ERROR"):
            self.assertEqual(netflix.refresh({"DE"}), 0)
        self.assertEqual(NetflixTop10Entry.objects.count(), 1)

    def test_refresh_keeps_rows_on_html_body(self):
        """Refresh keeps rows on html body."""
        _stored(date(2026, 11, 16))
        with (
            self._get(_response(["<html>", "<body>blocked</body>"])),
            self.assertLogs(netflix.logger, "ERROR"),
        ):
            self.assertEqual(netflix.refresh({"DE"}), 0)
        self.assertEqual(NetflixTop10Entry.objects.count(), 1)

    def test_refresh_keeps_rows_on_bad_rank_value(self):
        """Refresh keeps rows on bad rank value."""
        _stored(date(2026, 11, 16))
        lines = _tsv(_line("DE", "2026-11-23", "TV", "abc", "Show"))
        with self._get(_response(lines)), self.assertLogs(netflix.logger, "ERROR"):
            self.assertEqual(netflix.refresh({"DE"}), 0)
        self.assertEqual(NetflixTop10Entry.objects.count(), 1)

    def test_retention_keeps_exactly_8_weeks(self):
        """The newest week and the 7 before it are kept, older weeks go."""
        _stored(date(2026, 9, 28), rank=1)  # 8 weeks before newest: 9th week
        for weeks_back in range(1, 8):  # 7 older weeks, kept
            _stored(date(2026, 11, 23) - timedelta(weeks=weeks_back), rank=2)
        lines = _tsv(_line("DE", "2026-11-23", "TV", 1, "Show"))
        with self._get(_response(lines)):
            netflix.refresh({"DE"})
        weeks = set(NetflixTop10Entry.objects.values_list("week", flat=True))
        self.assertEqual(len(weeks), netflix.RETENTION_WEEKS)
        self.assertEqual(min(weeks), date(2026, 10, 5))
        self.assertNotIn(date(2026, 9, 28), weeks)

    def test_unmatched_stored_with_null_tmdb_id(self):
        """Unmatched stored with null tmdb id."""
        self.match.return_value = None
        lines = _tsv(_line("DE", "2026-11-23", "TV", 1, "Nope"))
        with self._get(_response(lines)):
            self.assertEqual(netflix.refresh({"DE"}), 1)
        entry = NetflixTop10Entry.objects.get()
        self.assertIsNone(entry.tmdb_id)
        self.assertIsNone(entry.media_type)

    def test_matched_row_stores_tmdb_id(self):
        """Matched row stores tmdb id."""
        lines = _tsv(_line("DE", "2026-11-23", "TV", 1, "Show", "Show: Season 1"))
        with self._get(_response(lines)):
            netflix.refresh({"DE"})
        entry = NetflixTop10Entry.objects.get()
        self.assertEqual((entry.tmdb_id, entry.media_type), ("1", "tv"))
        self.assertEqual(entry.season_title, "Show: Season 1")

    def test_tmdb_error_during_matching_writes_nothing(self):
        """A TMDB failure while matching keeps stored rows and writes nothing."""
        old = _stored(date(2026, 11, 16), title="Old")
        self.match.side_effect = ProviderAPIError(Sources.TMDB.value, Exception("503"))
        lines = _tsv(
            _line("DE", "2026-11-23", "TV", 1, "Show"),
            _line("DE", "2026-11-23", "TV", 2, "Other"),
        )
        with (
            self._get(_response(lines)),
            self.assertLogs(netflix.logger, "ERROR") as logs,
        ):
            self.assertEqual(netflix.refresh({"DE"}), 0)
        self.assertIn("matching failed", "\n".join(logs.output))
        self.assertEqual(list(NetflixTop10Entry.objects.all()), [old])
        old.refresh_from_db()
        self.assertEqual(old.show_title, "Old")

    def test_task_survives_tmdb_error_during_matching(self):
        """The Celery task returns 0 instead of raising."""
        _make_user("a", "DE")
        self.match.side_effect = ProviderAPIError(Sources.TMDB.value, Exception("503"))
        lines = _tsv(_line("DE", "2026-11-23", "TV", 1, "Show"))
        with self._get(_response(lines)), self.assertLogs(netflix.logger, "ERROR"):
            self.assertEqual(tasks.refresh_netflix_top10(), 0)
        self.assertFalse(NetflixTop10Entry.objects.exists())

    def test_no_rows_for_countries_logs_week_and_countries(self):
        """A file without rows for the countries in use logs why at INFO."""
        lines = _tsv(_line("US", "2026-11-23", "TV", 1, "Show"))
        with (
            self._get(_response(lines)),
            self.assertLogs(netflix.logger, "INFO") as logs,
        ):
            self.assertEqual(netflix.refresh({"SE", "DE"}), 0)
        (message,) = [record.getMessage() for record in logs.records]
        self.assertEqual(
            message, "Netflix top 10 has no rows for DE, SE in week 2026-11-23"
        )
        self.assertFalse(NetflixTop10Entry.objects.exists())

    def test_task_returns_refresh_count(self):
        """Task returns refresh count."""
        with patch.object(tasks, "netflix_refresh", return_value=3) as refresh:
            self.assertEqual(tasks.refresh_netflix_top10(), 3)
        refresh.assert_called_once_with()


class RefreshCommandTests(TestCase):
    """Behaviour of the refresh_netflix_top10 command."""

    def _call(self, *args):
        call_command("refresh_netflix_top10", *args, stdout=StringIO())

    def test_if_empty_enqueues_only_when_empty(self):
        """If empty enqueues only when empty."""
        with patch.object(tasks.refresh_netflix_top10, "delay") as delay:
            self._call("--if-empty")
            delay.assert_called_once_with()
            delay.reset_mock()
            _stored(date(2026, 11, 23))
            self._call("--if-empty")
            delay.assert_not_called()

    def test_if_empty_never_raises_when_broker_down(self):
        """If empty never raises when broker down."""
        with (
            patch.object(
                tasks.refresh_netflix_top10,
                "delay",
                side_effect=OSError("broker down"),
            ),
            self.assertLogs("app.management.commands.refresh_netflix_top10", "WARNING"),
        ):
            self._call("--if-empty")

    def test_without_flag_runs_refresh_inline(self):
        """Without flag runs refresh inline."""
        with patch.object(tasks, "netflix_refresh", return_value=0) as refresh:
            self._call()
        refresh.assert_called_once_with()
