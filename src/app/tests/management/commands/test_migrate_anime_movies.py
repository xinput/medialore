from datetime import UTC, datetime
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from app.models import Anime, Item, MediaTypes, Movie, Sources, Status


class MigrateAnimeMoviesTests(TestCase):
    """Test the migrate_anime_movies management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_movie(self, tmdb_id, title, **kwargs):
        """Create a Movie row backed by a TMDB-sourced Item.

        Reuses an existing Item for repeat calls with the same tmdb_id,
        matching real usage - Item is shared/deduped across watch instances,
        only the Movie row itself is separate per watch.
        """
        item, _ = Item.objects.get_or_create(
            media_id=str(tmdb_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={
                "title": title,
                "image": "http://example.com/poster.jpg",
            },
        )
        defaults = {
            "status": Status.COMPLETED.value,
            "score": None,
            "notes": "",
            "progress": 1,
            "end_date": None,
        }
        defaults.update(kwargs)
        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"max_progress": 1}
            return Movie.objects.create(item=item, user=self.user, **defaults)

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_dry_run_writes_nothing(self, mock_fetch):
        """Test dry-run (no --apply) performs zero database writes."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        self._create_movie(10494, "Perfect Blue")

        out = StringIO()
        call_command("migrate_anime_movies", stdout=out)

        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(Anime.objects.count(), 0)
        self.assertIn("WOULD MIGRATE", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_migrates_anime_movie(self, mock_fetch):
        """Test --apply moves a mapped Movie row onto Anime and deletes the Movie."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        end_date = datetime(2024, 1, 1, tzinfo=UTC)
        self._create_movie(
            10494,
            "Perfect Blue",
            score=9,
            notes="great movie",
            end_date=end_date,
        )

        out = StringIO()
        call_command("migrate_anime_movies", "--apply", stdout=out)

        self.assertEqual(Movie.objects.count(), 0)
        anime = Anime.objects.get(item__media_id="10494")
        self.assertEqual(anime.item.source, Sources.TMDB.value)
        self.assertEqual(anime.item.media_type, MediaTypes.ANIME.value)
        self.assertEqual(anime.item.title, "Perfect Blue")
        self.assertEqual(anime.score, 9)
        self.assertEqual(anime.notes, "great movie")
        self.assertEqual(anime.status, Status.COMPLETED.value)
        self.assertEqual(anime.progress, 1)
        self.assertEqual(anime.end_date, end_date)
        self.assertIn("MIGRATED", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_skips_non_anime_movies(self, mock_fetch):
        """Test a Movie row with no MAL mapping is left alone."""
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        self._create_movie(603, "The Matrix")

        out = StringIO()
        call_command("migrate_anime_movies", "--apply", stdout=out)

        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(Anime.objects.count(), 0)
        self.assertIn("found no anime", out.getvalue())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_preserves_repeat_watches_as_separate_anime_rows(self, mock_fetch):
        """Two Movie rows for the same item (rewatch) both become Anime rows.

        Neither Movie nor Anime enforces uniqueness on (user, item) - multiple
        rows represent separate watch instances. An earlier version of this
        command deleted the second row instead of migrating it, silently
        losing that watch's date/notes with no way to recover them. Score is
        shared across repeats (a rating of the movie, not of one watch-through
        - see Media.sync_score_to_repeats), so both rows end up with the score
        from whichever repeat was saved last; end_date stays independent per
        row.
        """
        mock_fetch.return_value = {"tmdb_movie:10494": {"mal:437": {}}}
        first_watch = datetime(2023, 1, 1, tzinfo=UTC)
        second_watch = datetime(2024, 6, 1, tzinfo=UTC)
        self._create_movie(10494, "Perfect Blue", score=7, end_date=first_watch)
        self._create_movie(10494, "Perfect Blue", score=9, end_date=second_watch)

        out = StringIO()
        call_command("migrate_anime_movies", "--apply", stdout=out)

        self.assertEqual(Movie.objects.count(), 0)
        anime_rows = Anime.objects.filter(item__media_id="10494")
        self.assertEqual(anime_rows.count(), 2)
        self.assertEqual(
            sorted(anime_rows.values_list("score", "end_date")),
            sorted([(9, first_watch), (9, second_watch)]),
        )
        self.assertEqual(out.getvalue().count("MIGRATED"), 3)

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_error_in_one_row_does_not_abort_run(self, mock_fetch):
        """Test a row raising an error is reported but doesn't stop the others."""
        mock_fetch.return_value = {
            "tmdb_movie:10494": {"mal:437": {}},
            "tmdb_movie:111": {"mal:222": {}},
        }
        self._create_movie(10494, "Perfect Blue")
        self._create_movie(111, "Another Anime Movie")

        out = StringIO()
        with patch(
            "app.management.commands.migrate_anime_movies.Item.objects.get_or_create",
            side_effect=RuntimeError("boom"),
        ):
            call_command("migrate_anime_movies", "--apply", stdout=out)

        # Neither row's transaction commits, but both are independently
        # attempted and reported - one bad row must not abort the whole run.
        self.assertEqual(Movie.objects.count(), 2)
        detail_lines = [
            line
            for line in out.getvalue().splitlines()
            if line.strip().startswith("- ") and "SKIPPED: error" in line
        ]
        self.assertEqual(len(detail_lines), 2)
        self.assertIn("SKIPPED: error (boom): 2", out.getvalue())
