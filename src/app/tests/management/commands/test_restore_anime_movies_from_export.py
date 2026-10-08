import csv
import tempfile
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase

from app.models import Anime, Item, MediaTypes, Movie, Sources, Status

EXPORT_HEADER = [
    "media_id",
    "source",
    "media_type",
    "title",
    "image",
    "season_number",
    "episode_number",
    "score",
    "status",
    "notes",
    "start_date",
    "end_date",
    "progress",
    "created_at",
    "progressed_at",
]


class RestoreAnimeMoviesFromExportTests(TestCase):
    """Test the restore_anime_movies_from_export management command."""

    def setUp(self):
        """Create a user and a scratch directory for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        self.tmp_dir = Path(tmp_dir.name)

    def _write_csv(self, rows):
        """Write an export-shaped CSV file and return its path."""
        csv_path = self.tmp_dir / "export.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=EXPORT_HEADER)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        return csv_path

    def _movie_row(self, **overrides):
        row = {
            "media_id": "10494",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.MOVIE.value,
            "title": "Perfect Blue",
            "image": "http://example.com/poster.jpg",
            "season_number": "",
            "episode_number": "",
            "score": "9",
            "status": Status.COMPLETED.value,
            "notes": "great movie",
            "start_date": "",
            "end_date": "2023-01-01 00:00:00+00:00",
            "progress": "1",
            "created_at": "2023-01-01 00:00:00+00:00",
            "progressed_at": "2023-01-01 00:00:00+00:00",
        }
        row.update(overrides)
        return row

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_dry_run_writes_nothing(self, mock_fetch):
        """Test dry-run (no --apply) performs zero database writes."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        csv_path = self._write_csv([self._movie_row()])

        out = StringIO()
        call_command(
            "restore_anime_movies_from_export",
            str(csv_path),
            self.user.username,
            stdout=out,
        )

        self.assertEqual(Anime.objects.count(), 0)
        self.assertEqual(Movie.objects.count(), 0)
        self.assertIn("WOULD RESTORE", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_restores_missing_row(self, mock_fetch):
        """Test --apply recreates an Anime row for a watch missing from the DB."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        csv_path = self._write_csv([self._movie_row()])

        out = StringIO()
        call_command(
            "restore_anime_movies_from_export",
            str(csv_path),
            self.user.username,
            "--apply",
            stdout=out,
        )

        anime = Anime.objects.get(item__media_id="10494")
        self.assertEqual(anime.item.source, Sources.TMDB.value)
        self.assertEqual(anime.item.media_type, MediaTypes.ANIME.value)
        self.assertEqual(anime.item.title, "Perfect Blue")
        self.assertEqual(anime.score, 9)
        self.assertEqual(anime.notes, "great movie")
        self.assertEqual(anime.status, Status.COMPLETED.value)
        self.assertEqual(anime.progress, 1)
        self.assertEqual(
            anime.end_date,
            datetime(2023, 1, 1, tzinfo=UTC),
        )
        self.assertIn("RESTORED", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_skips_row_that_already_exists_as_anime(self, mock_fetch):
        """Test a row already present as Anime (same end_date) is left alone."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        end_date = datetime(2023, 1, 1, tzinfo=UTC)
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            title="Perfect Blue",
            image="http://example.com/poster.jpg",
        )
        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"max_progress": 1}
            Anime.objects.create(
                item=item,
                user=self.user,
                status=Status.COMPLETED.value,
                progress=1,
                end_date=end_date,
            )

        csv_path = self._write_csv([self._movie_row()])

        out = StringIO()
        call_command(
            "restore_anime_movies_from_export",
            str(csv_path),
            self.user.username,
            "--apply",
            stdout=out,
        )

        self.assertEqual(Anime.objects.filter(item=item).count(), 1)
        self.assertIn("found nothing missing", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_skips_row_that_already_exists_as_movie(self, mock_fetch):
        """Test a row still present as Movie (not yet migrated) is left alone."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        end_date = datetime(2023, 1, 1, tzinfo=UTC)
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Perfect Blue",
            image="http://example.com/poster.jpg",
        )
        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"max_progress": 1}
            Movie.objects.create(
                item=item,
                user=self.user,
                status=Status.COMPLETED.value,
                progress=1,
                end_date=end_date,
            )

        csv_path = self._write_csv([self._movie_row()])

        out = StringIO()
        call_command(
            "restore_anime_movies_from_export",
            str(csv_path),
            self.user.username,
            "--apply",
            stdout=out,
        )

        self.assertEqual(Movie.objects.filter(item=item).count(), 1)
        self.assertEqual(Anime.objects.count(), 0)
        self.assertIn("found nothing missing", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_ignores_non_anime_movies(self, mock_fetch):
        """Test a Movie row with no MAL mapping is ignored."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        csv_path = self._write_csv(
            [self._movie_row(media_id="603", title="The Matrix")],
        )

        out = StringIO()
        call_command(
            "restore_anime_movies_from_export",
            str(csv_path),
            self.user.username,
            "--apply",
            stdout=out,
        )

        self.assertEqual(Anime.objects.count(), 0)
        self.assertIn("found nothing missing", out.getvalue())

    def test_unknown_username_raises(self):
        """Test an unknown username raises CommandError instead of writing anything."""
        csv_path = self._write_csv([self._movie_row()])

        with self.assertRaises(CommandError):
            call_command(
                "restore_anime_movies_from_export",
                str(csv_path),
                "does-not-exist",
            )
