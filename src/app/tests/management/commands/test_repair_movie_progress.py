from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from app.models import Item, MediaTypes, Movie, Sources, Status


class RepairMovieProgressTests(TestCase):
    """Test the repair_movie_progress management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_movie(self, media_id, status, progress):
        item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="http://example.com/movie.jpg",
        )
        movie = Movie(item=item, user=self.user, status=status, progress=progress)
        # save_base bypasses Media.save()'s own status-driven progress
        # fix-up, building a row stuck in the pre-fix imported state.
        Movie.save_base(movie)
        return movie

    def test_dry_run_leaves_progress_untouched(self):
        """Test dry-run reports the stuck movie without writing anything."""
        stuck = self._create_movie("1", Status.COMPLETED.value, 0)

        out = StringIO()
        call_command("repair_movie_progress", stdout=out)

        stuck.refresh_from_db()
        self.assertEqual(stuck.progress, 0)
        self.assertIn("DRY RUN", out.getvalue())
        self.assertIn("Found 1", out.getvalue())

    def test_apply_fixes_stuck_completed_movies(self):
        """Test --apply sets progress=1 on a Completed movie stuck at 0."""
        stuck = self._create_movie("1", Status.COMPLETED.value, 0)

        out = StringIO()
        call_command("repair_movie_progress", "--apply", stdout=out)

        stuck.refresh_from_db()
        self.assertEqual(stuck.progress, 1)
        self.assertIn("Fixed 1 movies", out.getvalue())

    def test_apply_leaves_non_completed_movies_alone(self):
        """Test --apply doesn't touch a movie that isn't Completed."""
        in_progress = self._create_movie("2", Status.IN_PROGRESS.value, 0)

        call_command("repair_movie_progress", "--apply", stdout=StringIO())

        in_progress.refresh_from_db()
        self.assertEqual(in_progress.progress, 0)

    def test_apply_leaves_already_correct_movies_alone(self):
        """Test --apply doesn't touch a movie that's already progress=1."""
        fine = self._create_movie("3", Status.COMPLETED.value, 1)

        call_command("repair_movie_progress", "--apply", stdout=StringIO())

        fine.refresh_from_db()
        self.assertEqual(fine.progress, 1)

    def test_no_stuck_movies_reports_nothing_to_do(self):
        """Test the command reports cleanly when there's nothing to fix."""
        out = StringIO()
        call_command("repair_movie_progress", "--apply", stdout=out)

        self.assertIn("No stuck movies found", out.getvalue())
