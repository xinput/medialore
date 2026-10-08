from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from app.models import Item, MediaTypes, Sources


class BackfillAnimeSeriesTitlesTests(TestCase):
    """Test the backfill_anime_series_titles management command."""

    def _create_item(self, **kwargs):
        defaults = {
            "media_id": "305074",
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.ANIME_SERIES.value,
            "title": "Stale English Title",
            "image": "http://example.com/poster.jpg",
        }
        defaults.update(kwargs)
        return Item.objects.create(**defaults)

    @patch("app.providers.anime_metadata.series")
    def test_dry_run_writes_nothing(self, mock_series):
        """Test dry-run (no --apply) performs zero database writes."""
        item = self._create_item()

        out = StringIO()
        call_command("backfill_anime_series_titles", stdout=out)

        item.refresh_from_db()
        self.assertEqual(item.title, "Stale English Title")
        self.assertIn("WOULD MIGRATE", out.getvalue())
        mock_series.assert_not_called()

    @patch("app.providers.anime_metadata.series")
    def test_apply_normalizes_series_family_together(self, mock_series):
        """Test AnimeSeries/AnimeSeason/AnimeEpisode rows update together, one fetch.

        Season and Episode rows must end up with the series' own title, not
        a season name or episode name - mirrors the existing invariant that
        Item.title for those media types is always the parent series' title.
        """
        mock_series.return_value = {"title": "Aktualisierter Serientitel"}
        series_item = self._create_item()
        season_item = self._create_item(
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
        )
        episode_item = self._create_item(
            media_type=MediaTypes.ANIME_EPISODE.value,
            season_number=1,
            episode_number=1,
        )

        out = StringIO()
        call_command("backfill_anime_series_titles", "--apply", stdout=out)

        mock_series.assert_called_once_with("305074")
        for item in (series_item, season_item, episode_item):
            item.refresh_from_db()
            self.assertEqual(item.title, "Aktualisierter Serientitel")
        self.assertIn("MIGRATED (3 rows)", out.getvalue())

    @patch("app.providers.anime_metadata.series")
    def test_apply_skips_series_not_found_on_tvdb(self, mock_series):
        """Test a series no longer found on TVDB is skipped, not crashed on."""
        mock_series.return_value = None
        item = self._create_item()

        out = StringIO()
        call_command("backfill_anime_series_titles", "--apply", stdout=out)

        item.refresh_from_db()
        self.assertEqual(item.title, "Stale English Title")
        self.assertIn("SKIPPED: not found on TVDB", out.getvalue())

    @patch("app.providers.anime_metadata.series")
    def test_error_in_one_series_does_not_abort_run(self, mock_series):
        """Test a series raising an error is reported but doesn't stop the others."""
        mock_series.side_effect = [
            RuntimeError("boom"),
            {"title": "OK"},
        ]
        self._create_item(media_id="305074")
        self._create_item(media_id="424536")

        out = StringIO()
        call_command("backfill_anime_series_titles", "--apply", stdout=out)

        self.assertIn("SKIPPED: error (boom)", out.getvalue())
        self.assertIn("MIGRATED", out.getvalue())

    def test_no_tvdb_anime_items_reports_nothing_found(self):
        """Test an empty database reports nothing found, not an empty crash."""
        out = StringIO()
        call_command("backfill_anime_series_titles", "--apply", stdout=out)

        self.assertIn("No TVDB-sourced anime Items found", out.getvalue())
