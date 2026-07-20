from django.core.management.base import BaseCommand
from django.db import transaction
from simple_history.utils import bulk_update_with_history

from app.models import Movie, Status


class Command(BaseCommand):
    """Backfill progress=1 on Completed movies stuck at progress=0.

    MovieForm has no "progress" field (watching a movie is binary, nothing
    to expose in the UI), so the Yamtrack/Marquee CSV importer's
    form-then-bulk_create path never set it and Media.save()'s own
    status-driven default is skipped by bulk_create too. Every movie
    imported that way before the fix in yamtrack.py landed at progress=0
    regardless of status, which hides it from Recently Watched (its
    progress > 0 gate). This is a one-time backfill for that already-stale
    data; the forward-going fix lives in yamtrack.py's _process_row.

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Set progress=1 on Completed Movie rows stuck at progress=0. "
        "Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually fix the stuck movies. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Find Completed movies with progress=0 and fix them (or report it would)."""
        apply_changes = options["apply"]

        stuck_movies = list(
            Movie.objects.filter(
                status=Status.COMPLETED.value,
                progress=0,
            ).select_related("item"),
        )

        if not stuck_movies:
            self.stdout.write(self.style.WARNING("No stuck movies found."))
            return

        mode = "APPLY" if apply_changes else "DRY RUN"
        self.stdout.write(
            f"[{mode}] Found {len(stuck_movies)} Completed movies with progress=0:",
        )
        for movie in stuck_movies:
            self.stdout.write(f"  - {movie}")

        if apply_changes:
            for movie in stuck_movies:
                movie.progress = 1
            with transaction.atomic():
                bulk_update_with_history(stuck_movies, Movie, fields=["progress"])
            self.stdout.write(self.style.SUCCESS(f"Fixed {len(stuck_movies)} movies."))
        else:
            self.stdout.write("Re-run with --apply to fix these.")
