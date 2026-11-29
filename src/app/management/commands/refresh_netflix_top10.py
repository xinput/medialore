import logging

from django.core.management.base import BaseCommand

from app import tasks
from app.models import NetflixTop10Entry

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Refresh the Netflix top 10 data."""

    help = "Refresh the Netflix top 10 data"

    def add_arguments(self, parser):
        """Add command arguments."""
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Enqueue the refresh task only when no data is stored",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Run the refresh, or enqueue it when requested."""
        if options["if_empty"]:
            if NetflixTop10Entry.objects.exists():
                return
            try:
                tasks.refresh_netflix_top10.delay()
            except Exception:
                logger.warning(
                    "Could not enqueue Netflix top 10 refresh",
                    exc_info=True,
                )
            return
        written = tasks.netflix_refresh()
        self.stdout.write(f"Wrote {written} Netflix top 10 rows")
