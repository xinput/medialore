"""Restore concert posters whose files are missing, then search new ones."""

from django.core.management.base import BaseCommand

from app.concerts import artwork

# More than any one user tracks; each event is searched once.
MAX_EVENTS = 10000


class Command(BaseCommand):
    """Run the poster repair and search now instead of waiting for the night."""

    help = "Restore missing concert poster files and search posters for the rest"

    def handle(self, *args, **options):  # noqa: ARG002
        """Repair, then search every event without a poster once."""
        repaired = artwork.repair_missing_files()
        self.stdout.write(f"Missing poster files: {repaired}")
        found = 0
        for event in artwork.events_without_poster(MAX_EVENTS):
            found += artwork.find_poster(event)
        self.stdout.write(f"Posters found by search: {found}")
