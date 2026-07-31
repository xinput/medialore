from django.core.management.base import BaseCommand
from django.db import transaction

from app.models import Anime, Item, MediaTypes, Movie, Sources
from app.providers import anime_mappings


class Command(BaseCommand):
    """Migrate Movie rows that are actually anime movies over to the Anime model.

    Anime-movie detection (Plex/Jellyfin/Emby webhooks, Trakt/IMDb imports)
    was added after some anime movies had already been imported as plain
    Movie rows. This reclassifies those rows using the exact same MAL/
    AniBridge mapping lookup those paths use now - a Movie's TMDB id maps
    to a MAL id. The Movie's existing Item is already TMDB-sourced, so its
    title/image are reused as-is; no provider metadata is refetched.

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Migrate Movie rows that are actually anime movies (per the MAL/"
        "AniBridge mapping) over to the Anime model. Dry-run by default; "
        "pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the migration. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Find Movie rows that are anime, migrate (or preview) them, and report."""
        apply_changes = options["apply"]
        mapping_data = anime_mappings.fetch_mapping_data()

        movie_rows = list(Movie.objects.select_related("item", "user"))
        matches = [
            movie
            for movie in movie_rows
            if anime_mappings.get_mal_id_from_tmdb_movie(
                mapping_data,
                movie.item.media_id,
            )[0]
        ]

        results = [self._process_row(movie, apply_changes) for movie in matches]
        self._print_report(results, apply_changes, len(movie_rows))

    def _process_row(self, movie, apply_changes):
        """Migrate (or preview migrating) a single Movie row.

        Returns (title, outcome_label) for reporting.
        """
        title = movie.item.title

        if not apply_changes:
            return title, "WOULD MIGRATE"

        try:
            with transaction.atomic():
                outcome = self._migrate_row(movie)
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, outcome

    @staticmethod
    def _migrate_row(movie):
        """Move a Movie row's data onto a new Anime row, then delete the Movie row.

        Runs inside the caller's transaction. Always creates one Anime row
        per Movie row, even if the user already has another Anime row for
        this exact item - neither Movie nor Anime enforces uniqueness on
        (user, item), since multiple rows there represent separate watch/
        rewatch instances (e.g. Trakt imports one Movie row per distinct
        watched_at). Silently dropping a Movie row instead of migrating it
        would delete that watch's score/date/notes with no way to recover
        them - HistoricalRecords is configured with cascade_delete_history,
        so deleting a row deletes its audit trail too.
        """
        item, _ = Item.objects.get_or_create(
            media_id=movie.item.media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            defaults={
                "title": movie.item.title,
                "title_en": movie.item.title_en,
                "image": movie.item.image,
            },
        )

        anime = Anime(
            item=item,
            user=movie.user,
            score=movie.score,
            progress=movie.progress,
            status=movie.status,
            start_date=movie.start_date,
            end_date=movie.end_date,
            notes=movie.notes,
        )
        anime.progressed_at = movie.progressed_at
        Anime.save_base(anime)

        movie.delete()

        return "MIGRATED"

    def _print_report(self, results, apply_changes, total_checked):
        """Print the per-row outcomes and an aggregate summary."""
        mode = "APPLY" if apply_changes else "DRY RUN"

        if not results:
            self.stdout.write(
                self.style.WARNING(
                    f"[{mode}] Checked {total_checked} Movie rows, found no anime.",
                ),
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"[{mode}] Checked {total_checked} Movie rows, "
                f"{len(results)} are anime:",
            ),
        )
        for title, outcome in results:
            self.stdout.write(f"  - {title}: {outcome}")

        summary = {}
        for _title, outcome in results:
            summary[outcome] = summary.get(outcome, 0) + 1

        self.stdout.write("\nSummary:")
        for outcome, count in sorted(summary.items()):
            self.stdout.write(f"  {outcome}: {count}")
