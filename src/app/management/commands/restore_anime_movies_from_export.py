import csv
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from app.models import Anime, Item, MediaTypes, Movie, Sources
from app.providers import anime_mappings

User = get_user_model()


class Command(BaseCommand):
    """Restore anime-movie watch instances missing after a lossy migration run.

    An earlier version of migrate_anime_movies deleted a Movie row instead
    of migrating it whenever the user already had another Anime row for the
    same item - silently dropping repeat-watch instances (score/date/notes),
    since neither Movie nor Anime enforces uniqueness on (user, item) and
    HistoricalRecords is configured with cascade_delete_history, so no audit
    trail survived either.

    This reads a CSV produced by Almanac's own data export (Settings ->
    Export Data) and, for every exported row that is a Movie whose TMDB id
    maps to a MAL id (i.e. should be an Anime row) and has no matching Movie
    or Anime instance in the database for this user and end_date, recreates
    it as an Anime row using the export's captured field values. Existing
    rows are left untouched - this only fills in gaps that are actually
    missing, it never overwrites or duplicates. Only useful if the export
    was taken before the lossy migration ran.

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Restore anime-movie rows missing from a lossy migrate_anime_movies "
        "run, from a CSV export (Settings > Export Data). Dry-run by "
        "default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the CSV path, target username, and --apply flag."""
        parser.add_argument("csv_path", help="Path to the exported CSV file.")
        parser.add_argument("username", help="Username the export belongs to.")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the restore. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Find missing anime-movie rows in the export, restore (or preview), report."""
        apply_changes = options["apply"]

        try:
            user = User.objects.get(username=options["username"])
        except User.DoesNotExist as exc:
            msg = f"No user named {options['username']!r}"
            raise CommandError(msg) from exc

        csv_path = Path(options["csv_path"])
        with csv_path.open(newline="", encoding="utf-8") as csv_file:
            movie_rows = [
                row
                for row in csv.DictReader(csv_file)
                if row.get("media_type") == MediaTypes.MOVIE.value
            ]

        mapping_data = anime_mappings.fetch_mapping_data()
        results = [
            outcome
            for row in movie_rows
            if (
                outcome := self._process_row(row, user, mapping_data, apply_changes)
            )
            is not None
        ]

        self._print_report(results, apply_changes, len(movie_rows))

    def _process_row(self, row, user, mapping_data, apply_changes):
        """Restore (or preview restoring) a single exported Movie row.

        Returns (title, outcome_label), or None if this row isn't anime or
        already exists in the database (nothing to do, not reported).
        """
        tmdb_id = row["media_id"]
        title = row["title"]

        mal_id, _ = anime_mappings.get_mal_id_from_tmdb_movie(mapping_data, tmdb_id)
        if not mal_id:
            return None

        end_date = parse_datetime(row["end_date"]) if row.get("end_date") else None

        already_exists = (
            Movie.objects.filter(
                user=user,
                item__media_id=tmdb_id,
                item__source=Sources.TMDB.value,
                end_date=end_date,
            ).exists()
            or Anime.objects.filter(
                user=user,
                item__media_id=tmdb_id,
                item__source=Sources.TMDB.value,
                item__media_type=MediaTypes.ANIME.value,
                end_date=end_date,
            ).exists()
        )
        if already_exists:
            return None

        if not apply_changes:
            return title, "WOULD RESTORE"

        self._restore_row(row, user, tmdb_id, end_date)
        return title, "RESTORED"

    @staticmethod
    def _restore_row(row, user, tmdb_id, end_date):
        """Create the Item (if needed) and the Anime row from an exported row."""
        item, _ = Item.objects.get_or_create(
            media_id=tmdb_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            defaults={
                "title": row["title"],
                "title_en": row.get("title_en", ""),
                "image": row["image"],
            },
        )

        start_date = (
            parse_datetime(row["start_date"]) if row.get("start_date") else None
        )
        progressed_at = (
            parse_datetime(row["progressed_at"])
            if row.get("progressed_at")
            else end_date
        )

        anime = Anime(
            item=item,
            user=user,
            score=row["score"] or None,
            progress=int(row["progress"]) if row.get("progress") else 0,
            status=row["status"],
            start_date=start_date,
            end_date=end_date,
            notes=row.get("notes", ""),
        )
        anime.progressed_at = progressed_at
        Anime.save_base(anime)

    def _print_report(self, results, apply_changes, total_checked):
        """Print the per-row outcomes and an aggregate summary."""
        mode = "APPLY" if apply_changes else "DRY RUN"

        if not results:
            self.stdout.write(
                self.style.WARNING(
                    f"[{mode}] Checked {total_checked} exported Movie rows, "
                    "found nothing missing.",
                ),
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"[{mode}] Checked {total_checked} exported Movie rows, "
                f"{len(results)} were missing:",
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
