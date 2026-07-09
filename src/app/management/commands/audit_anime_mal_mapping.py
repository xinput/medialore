from django.core.management.base import BaseCommand

from app.models import Anime
from app.providers import anime_mappings


class Command(BaseCommand):
    """Read-only audit of how many tracked Anime rows would map to a TVDB series."""

    help = (
        "Read-only audit: for every tracked Anime row, report whether it maps "
        "cleanly to a TVDB series and season. Writes nothing to the database."
    )

    def handle(self, *args, **options):  # noqa: ARG002
        """Run the audit and print the report."""
        mapping_data = anime_mappings.fetch_mapping_data()

        mapped_count = 0
        ambiguous = set()
        not_found = set()

        for anime in Anime.objects.select_related("item").iterator():
            mal_id = int(anime.item.media_id)
            result = anime_mappings.classify_mal_mapping(
                mapping_data,
                mal_id,
                anime.progress,
            )

            if result.outcome == anime_mappings.NOT_FOUND:
                not_found.add((mal_id, anime.item.title))
            elif result.outcome == anime_mappings.SINGLE_CLEAN_CANDIDATE:
                mapped_count += 1
            else:
                # NO_CLEAN_CANDIDATE and MULTIPLE_CLEAN_CANDIDATES both mean
                # "doesn't resolve unambiguously" from a read-only audit's point
                # of view - the no-vs-multiple distinction only matters once
                # something is about to pick a candidate to write, which is
                # migrate_anime_to_series's job, not this command's.
                ambiguous.add((mal_id, anime.item.title))

        total = mapped_count + len(ambiguous) + len(not_found)
        if total == 0:
            self.stdout.write(self.style.WARNING("No Anime rows found."))
            return

        self.stdout.write(self.style.SUCCESS(f"Audited {total} Anime rows:"))
        self.stdout.write(
            f"  Maps cleanly: {mapped_count} ({mapped_count / total:.1%})",
        )
        self.stdout.write(
            f"  Ambiguous/out of range: {len(ambiguous)} "
            f"({len(ambiguous) / total:.1%})",
        )
        self.stdout.write(
            f"  Not found: {len(not_found)} ({len(not_found) / total:.1%})",
        )

        if not_found:
            self.stdout.write(self.style.WARNING("\nNot found (distinct titles):"))
            for mal_id, title in sorted(not_found):
                self.stdout.write(f"  - {title} (MAL id {mal_id})")

        if ambiguous:
            self.stdout.write(self.style.WARNING("\nAmbiguous (distinct titles):"))
            for mal_id, title in sorted(ambiguous):
                self.stdout.write(f"  - {title} (MAL id {mal_id})")
