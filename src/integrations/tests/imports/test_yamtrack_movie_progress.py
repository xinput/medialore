import io
from datetime import UTC, datetime

from django.contrib.auth import get_user_model
from django.test import TestCase

import app.forms  # noqa: F401 - force app.forms importable before yamtrack needs it
from app.models import Movie
from integrations.imports import yamtrack

CSV_HEADER = (
    "media_id,source,media_type,title,image,season_number,episode_number,"
    "score,progress,status,start_date,end_date,notes,progressed_at\n"
)


class MovieProgressOnImport(TestCase):
    """Test movie progress ends up correct after a CSV import.

    MovieForm has no "progress" field (watching a movie is binary,
    nothing to expose in the UI), so form validation never touches it, and
    the bulk_create used for CSV imports skips Media.save()'s own
    status-driven progress side effect too. Without an explicit set, a
    Completed movie imported from CSV silently stays at progress=0 forever,
    which hides it from Recently Watched (its progress > 0 gate).
    """

    def setUp(self):
        """Create a user to import movies for."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def test_completed_movie_gets_progress_one(self):
        """Test a Completed movie imports with progress=1."""
        row = (
            "10494,tmdb,movie,Perfect Blue,http://example.com/image.jpg,,,"
            "9.0,1,Completed,,2024-02-09,,2024-02-09T15:30:00Z\n"
        )
        csv_bytes = io.BytesIO((CSV_HEADER + row).encode("utf-8"))

        yamtrack.importer(csv_bytes, self.user, "new")

        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.status, "Completed")
        self.assertEqual(movie.progress, 1)
        # Regression guard: setting progress must not disturb the CSV's
        # real historical progressed_at via MonitorField's pre_save diff.
        self.assertEqual(
            movie.progressed_at,
            datetime(2024, 2, 9, 15, 30, tzinfo=UTC),
        )

    def test_in_progress_movie_stays_at_progress_zero(self):
        """Test an In progress movie imports with progress=0."""
        row = (
            "603,tmdb,movie,The Matrix,http://example.com/image.jpg,,,"
            ",0,In progress,2024-02-09,,,\n"
        )
        csv_bytes = io.BytesIO((CSV_HEADER + row).encode("utf-8"))

        yamtrack.importer(csv_bytes, self.user, "new")

        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.status, "In progress")
        self.assertEqual(movie.progress, 0)
