from django.core.management.base import BaseCommand
from django.db import transaction

from app.models import Item, MediaTypes, Sources
from app.providers import anime_metadata

SHOW_MEDIA_TYPES = [
    MediaTypes.ANIME_SERIES.value,
    MediaTypes.ANIME_SEASON.value,
    MediaTypes.ANIME_EPISODE.value,
]


class Command(BaseCommand):
    """Normalize existing TVDB-sourced anime Item titles to the instance language.

    Item.title used to freeze at whichever language TVDB returned when a row
    was first created (most write paths used get_or_create, whose defaults
    only apply on creation) - most anime-series write paths have now been
    converted to update_or_create so this won't recur, but existing rows
    created before that fix stay stuck in whatever language they were first
    seen in. This re-fetches TVDB metadata for every existing AnimeSeries/
    AnimeSeason/AnimeEpisode Item and normalizes `title` to the current
    TMDB_LANG setting (also used as TVDB's translation language - see
    tvdb.get_translation).

    AnimeSeason/AnimeEpisode rows for the same series share one
    anime_metadata.series() call and are bulk-updated together - `title` is
    always the series' own title for all three media types, never a
    season's or episode's own name.

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Normalize existing TVDB-sourced anime Item titles to the current "
        "instance language. Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the backfill. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Backfill (or preview) every TVDB-sourced anime series' Items, report."""
        apply_changes = options["apply"]

        media_ids = (
            Item.objects.filter(
                source=Sources.TVDB.value,
                media_type__in=SHOW_MEDIA_TYPES,
            )
            .values_list("media_id", flat=True)
            .distinct()
        )
        results = [
            self._process_series(media_id, apply_changes) for media_id in media_ids
        ]

        self._print_report(results, apply_changes)

    def _process_series(self, media_id, apply_changes):
        """Backfill (or preview) one anime series' Items. Returns (title, outcome)."""
        series_items = Item.objects.filter(
            source=Sources.TVDB.value,
            media_type__in=SHOW_MEDIA_TYPES,
            media_id=media_id,
        )
        title = series_items.first().title
        row_count = series_items.count()

        if not apply_changes:
            return title, f"WOULD MIGRATE ({row_count} rows)"

        try:
            with transaction.atomic():
                metadata = anime_metadata.series(media_id)
                if metadata is None:
                    return title, "SKIPPED: not found on TVDB"
                updated = series_items.update(title=metadata["title"])
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, f"MIGRATED ({updated} rows)"

    def _print_report(self, results, apply_changes):
        """Print the per-row outcomes and an aggregate summary."""
        mode = "APPLY" if apply_changes else "DRY RUN"

        if not results:
            self.stdout.write(
                self.style.WARNING(f"[{mode}] No TVDB-sourced anime Items found."),
            )
            return

        self.stdout.write(
            self.style.SUCCESS(f"[{mode}] Processed {len(results)} series:"),
        )
        for title, outcome in results:
            self.stdout.write(f"  - {title}: {outcome}")

        summary = {}
        for _title, outcome in results:
            bucket = outcome.split(" (")[0]
            summary[bucket] = summary.get(bucket, 0) + 1

        self.stdout.write("\nSummary:")
        for outcome, count in sorted(summary.items()):
            self.stdout.write(f"  {outcome}: {count}")
