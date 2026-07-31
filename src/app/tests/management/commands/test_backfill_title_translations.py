from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from app.models import Item, MediaTypes, Sources


class BackfillTitleTranslationsTests(TestCase):
    """Test the backfill_title_translations management command."""

    def _create_item(self, **kwargs):
        defaults = {
            "media_id": "10494",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.MOVIE.value,
            "title": "Ein Deutscher Titel",
            "title_en": "",
            "image": "http://example.com/poster.jpg",
        }
        defaults.update(kwargs)
        return Item.objects.create(**defaults)

    @patch("app.providers.tmdb.movie")
    def test_dry_run_writes_nothing(self, mock_movie):
        """Test dry-run (no --apply) performs zero database writes."""
        item = self._create_item()

        out = StringIO()
        call_command("backfill_title_translations", stdout=out)

        item.refresh_from_db()
        self.assertEqual(item.title, "Ein Deutscher Titel")
        self.assertEqual(item.title_en, "")
        self.assertIn("WOULD MIGRATE", out.getvalue())
        mock_movie.assert_not_called()

    @patch("app.providers.tmdb.movie")
    def test_apply_normalizes_movie_title_and_backfills_title_en(self, mock_movie):
        """Test --apply updates a Movie item's title and title_en."""
        mock_movie.return_value = {
            "title": "Ein Aktualisierter Titel",
            "title_en": "An Updated Title",
        }
        item = self._create_item()

        out = StringIO()
        call_command("backfill_title_translations", "--apply", stdout=out)

        item.refresh_from_db()
        self.assertEqual(item.title, "Ein Aktualisierter Titel")
        self.assertEqual(item.title_en, "An Updated Title")
        self.assertIn("MIGRATED", out.getvalue())

    @patch("app.providers.tmdb.movie")
    def test_apply_normalizes_anime_movie_item(self, mock_movie):
        """Test --apply also covers Anime(movie) items, via tmdb.movie()."""
        mock_movie.return_value = {
            "title": "Ein Anime Titel",
            "title_en": "An Anime Title",
        }
        item = self._create_item(media_type=MediaTypes.ANIME.value)

        call_command("backfill_title_translations", "--apply", stdout=StringIO())

        item.refresh_from_db()
        self.assertEqual(item.title, "Ein Anime Titel")
        self.assertEqual(item.title_en, "An Anime Title")

    @patch("app.providers.tmdb.tv")
    def test_apply_normalizes_show_family_together(self, mock_tv):
        """Test TV/Season/Episode rows for one show update together, one fetch.

        Season and Episode rows must end up with the show's own title, not
        a season name or episode name - mirrors the existing invariant that
        Item.title for those media types is always the parent show's title.
        """
        mock_tv.return_value = {
            "title": "Eine Aktualisierte Serie",
            "title_en": "An Updated Series",
        }
        tv_item = self._create_item(
            media_type=MediaTypes.TV.value,
            title="Eine Deutsche Serie",
        )
        season_item = self._create_item(
            media_type=MediaTypes.SEASON.value,
            title="Eine Deutsche Serie",
            season_number=1,
        )
        episode_item = self._create_item(
            media_type=MediaTypes.EPISODE.value,
            title="Eine Deutsche Serie",
            season_number=1,
            episode_number=1,
        )

        out = StringIO()
        call_command("backfill_title_translations", "--apply", stdout=out)

        mock_tv.assert_called_once_with("10494")
        for item in (tv_item, season_item, episode_item):
            item.refresh_from_db()
            self.assertEqual(item.title, "Eine Aktualisierte Serie")
            self.assertEqual(item.title_en, "An Updated Series")
        self.assertIn("MIGRATED (3 rows)", out.getvalue())

    @patch("app.providers.tmdb.movie")
    def test_error_in_one_row_does_not_abort_run(self, mock_movie):
        """Test a row raising an error is reported but doesn't stop the others."""
        mock_movie.side_effect = [RuntimeError("boom"), {"title": "OK", "title_en": ""}]
        self._create_item(media_id="10494")
        self._create_item(media_id="603")

        out = StringIO()
        call_command("backfill_title_translations", "--apply", stdout=out)

        self.assertIn("SKIPPED: error (boom)", out.getvalue())
        self.assertIn("MIGRATED", out.getvalue())

    def test_no_tmdb_items_reports_nothing_found(self):
        """Test an empty database reports nothing found, not an empty crash."""
        out = StringIO()
        call_command("backfill_title_translations", "--apply", stdout=out)

        self.assertIn("No TMDB-sourced Items found", out.getvalue())
