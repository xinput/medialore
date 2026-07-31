from django.core.management.base import BaseCommand
from django.db import transaction

from app.models import Item, MediaTypes, Sources
from app.providers import tmdb

SHOW_MEDIA_TYPES = [
    MediaTypes.TV.value,
    MediaTypes.SEASON.value,
    MediaTypes.EPISODE.value,
]


class Command(BaseCommand):
    """Normalize existing TMDB-sourced Item titles and backfill title_en.

    Item.title used to freeze at whichever TMDB_LANG was active when a row
    was first created (most write paths used get_or_create, whose defaults
    only apply on creation), leaving titles mixed across languages for
    anything created before that write-path fix. This re-fetches TMDB
    metadata for every existing TMDB-sourced Movie/TV/Season/Episode/Anime
    (movie) Item, normalizes `title` to the instance's current TMDB_LANG,
    and populates `title_en` from TMDB's translations data.

    TV/Season/Episode rows for the same show share one tmdb.tv() call and
    are bulk-updated together - `title` is always the show's own title for
    all three (never a season's or episode's own name - see the
    Season.get_episode_item invariant this mirrors). Movie/Anime rows are
    refetched individually via tmdb.movie().

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Normalize existing TMDB-sourced Item titles and backfill title_en. "
        "Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the backfill. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Backfill (or preview) every TMDB-sourced Movie/Anime/show Item, report."""
        apply_changes = options["apply"]

        results = [
            *self._process_movie_like(MediaTypes.MOVIE.value, apply_changes),
            *self._process_movie_like(MediaTypes.ANIME.value, apply_changes),
            *self._process_shows(apply_changes),
        ]

        self._print_report(results, apply_changes)

    def _process_movie_like(self, media_type, apply_changes):
        """Backfill every Movie or Anime(movie) Item.

        Returns a list of (title, outcome).
        """
        items = Item.objects.filter(source=Sources.TMDB.value, media_type=media_type)
        return [self._process_movie_item(item, apply_changes) for item in items]

    def _process_movie_item(self, item, apply_changes):
        """Backfill (or preview) a single Movie/Anime Item. Returns (title, outcome)."""
        title = item.title

        if not apply_changes:
            return title, "WOULD MIGRATE"

        try:
            with transaction.atomic():
                metadata = tmdb.movie(item.media_id)
                Item.objects.filter(pk=item.pk).update(
                    title=metadata["title"],
                    title_en=metadata["title_en"],
                )
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, "MIGRATED"

    def _process_shows(self, apply_changes):
        """Backfill every TV/Season/Episode Item, grouped per show.

        Returns a list of (show_title, outcome) - one entry per distinct
        show, not per row, since a show's rows are updated together.
        """
        media_ids = (
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_type__in=SHOW_MEDIA_TYPES,
            )
            .values_list("media_id", flat=True)
            .distinct()
        )
        return [self._process_show(media_id, apply_changes) for media_id in media_ids]

    def _process_show(self, media_id, apply_changes):
        """Backfill (or preview) one show's TV/Season/Episode rows.

        Returns (show_title, outcome_label).
        """
        show_items = Item.objects.filter(
            source=Sources.TMDB.value,
            media_type__in=SHOW_MEDIA_TYPES,
            media_id=media_id,
        )
        title = show_items.first().title
        row_count = show_items.count()

        if not apply_changes:
            return title, f"WOULD MIGRATE ({row_count} rows)"

        try:
            with transaction.atomic():
                metadata = tmdb.tv(media_id)
                updated = show_items.update(
                    title=metadata["title"],
                    title_en=metadata["title_en"],
                )
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, f"MIGRATED ({updated} rows)"

    def _print_report(self, results, apply_changes):
        """Print the per-row outcomes and an aggregate summary."""
        mode = "APPLY" if apply_changes else "DRY RUN"

        if not results:
            self.stdout.write(
                self.style.WARNING(f"[{mode}] No TMDB-sourced Items found."),
            )
            return

        self.stdout.write(
            self.style.SUCCESS(f"[{mode}] Processed {len(results)} items:"),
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
