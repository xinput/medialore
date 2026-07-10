from datetime import UTC, datetime
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from simple_history.utils import bulk_create_with_history

from app.models import Anime, Game, Item, MediaTypes, Movie, Sources, Status


class RepairProgressedAtTests(TestCase):
    """Test the repair_progressed_at management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_bug_affected_movie(self, media_id, real_watched_at):
        """Build a Movie exactly as the pre-fix import bug left it: the live
        progressed_at defaults to "now" (construction time) while its
        historical snapshot correctly carries the real watched date, since
        `_history_date` was always honored - only progressed_at wasn't.
        """
        item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="http://example.com/movie.jpg",
        )
        movie = Movie(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        movie._history_date = real_watched_at
        bulk_create_with_history([movie], Movie, default_user=self.user)
        return Movie.objects.get(item=item)

    def test_dry_run_reports_without_writing(self):
        """Test dry-run (no --apply) reports WOULD REPAIR but writes nothing."""
        real_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(1, real_watched_at)
        wrong_progressed_at = movie.progressed_at
        self.assertNotEqual(wrong_progressed_at, real_watched_at)

        out = StringIO()
        call_command("repair_progressed_at", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, wrong_progressed_at)
        self.assertIn("WOULD REPAIR", out.getvalue())
        self.assertIn(str(real_watched_at), out.getvalue())

    def test_apply_repairs_a_mismatched_movie(self):
        """Test --apply backfills progressed_at from the historical record."""
        real_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(2, real_watched_at)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, real_watched_at)
        self.assertIn("REPAIRED", out.getvalue())

    def test_apply_leaves_an_already_correct_row_alone(self):
        """Test a row whose progressed_at already matches its history is untouched."""
        item = Item.objects.create(
            media_id="3",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Correct Movie",
            image="http://example.com/movie.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        original_progressed_at = movie.progressed_at

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, original_progressed_at)
        self.assertNotIn("REPAIRED", out.getvalue())
        self.assertNotIn("WOULD REPAIR", out.getvalue())

    def test_apply_leaves_a_since_updated_row_alone(self):
        """A row re-touched by a real save() after the buggy import must not
        be reverted back to its original (now-stale) import date.

        The buggy import leaves an EARLIEST history record with the real
        2019 watched date, but a later genuine progress update creates a
        SECOND, more recent history record whose date matches the row's
        current (correct) progressed_at. The command must compare against
        that most recent record, not the earliest one, or it would wrongly
        revert this already-correct row back to 2019.
        """
        original_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(7, original_watched_at)

        # Simulate a genuine later update: a normal save() correctly sets
        # progressed_at to now and appends a second, more recent history
        # record with a matching date - exactly what a real re-watch does.
        movie.score = 8
        movie.save()
        movie.refresh_from_db()
        self.assertEqual(movie.history.count(), 2)
        current_progressed_at = movie.progressed_at
        self.assertNotEqual(current_progressed_at, original_watched_at)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, current_progressed_at)
        self.assertNotIn("REPAIRED", out.getvalue())

    def test_apply_covers_multiple_media_types(self):
        """Test the command repairs mismatched rows across different models."""
        movie_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(4, movie_watched_at)

        game_watched_at = datetime(2020, 3, 1, 9, 0, tzinfo=UTC)
        game_item = Item.objects.create(
            media_id="5",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Bug-Affected Game",
            image="http://example.com/game.jpg",
        )
        game = Game(
            item=game_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=100,
        )
        game._history_date = game_watched_at
        bulk_create_with_history([game], Game, default_user=self.user)
        game = Game.objects.get(item=game_item)

        anime_watched_at = datetime(2021, 7, 15, 20, 0, tzinfo=UTC)
        anime_item = Item.objects.create(
            media_id="7",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Bug-Affected Anime",
            image="http://example.com/anime.jpg",
        )
        anime = Anime(
            item=anime_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=12,
        )
        anime._history_date = anime_watched_at
        bulk_create_with_history([anime], Anime, default_user=self.user)
        anime = Anime.objects.get(item=anime_item)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        game.refresh_from_db()
        anime.refresh_from_db()
        self.assertEqual(movie.progressed_at, movie_watched_at)
        self.assertEqual(game.progressed_at, game_watched_at)
        self.assertEqual(anime.progressed_at, anime_watched_at)

    def test_row_with_no_history_is_skipped_without_error(self):
        """Test a row with no historical record at all doesn't crash the run."""
        item = Item.objects.create(
            media_id="6",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="No History Movie",
            image="http://example.com/movie.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        movie.history.all().delete()

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        self.assertIn("no historical record", out.getvalue())
