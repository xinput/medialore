from django.core.management.base import BaseCommand
from django.db import transaction
from simple_history.utils import bulk_update_with_history

from app import providers
from app.models import AnimeSeason, Season, Status, UserMessageLevel


class Command(BaseCommand):
    """Complete In Progress seasons whose episodes are all actually watched.

    Season/AnimeSeason completion is normally driven by Episode/AnimeEpisode
    save events - a season only ever flips to Completed as a side effect of
    watching one of its episodes. Rows that reached full coverage before that
    completion check covered every code path (e.g. via a Trakt import episode
    processed out of broadcast order, prior to the fix that made completion
    depend on full coverage rather than "was the just-processed episode the
    finale") are stuck In Progress forever, since nothing will touch them
    again to retrigger the check. This is a one-time backfill for that
    already-stale data; the forward-going fix lives in Episode.save(),
    AnimeEpisode.save(), and the Trakt import completion checks.

    Dry-run by default - writes nothing unless --apply is passed. Each row is
    processed independently in its own transaction; a metadata/provider error
    on one row is reported and skipped rather than aborting the whole run.
    """

    help = (
        "Complete In Progress Season/AnimeSeason rows whose episodes are all "
        "actually watched. Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually complete the stuck seasons. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Scan In Progress seasons and complete any that are fully watched."""
        apply_changes = options["apply"]

        results = [
            self._process_season(
                season,
                apply_changes,
                metadata_type="tv_with_seasons",
                related_field="related_tv",
            )
            for season in Season.objects.filter(
                status=Status.IN_PROGRESS.value,
            ).select_related("item", "related_tv__item")
        ]
        results += [
            self._process_season(
                season,
                apply_changes,
                metadata_type="anime_series_with_seasons",
                related_field="related_series",
            )
            for season in AnimeSeason.objects.filter(
                status=Status.IN_PROGRESS.value,
            ).select_related("item", "related_series__item")
        ]

        self._print_report(results, apply_changes)

    def _process_season(self, season, apply_changes, metadata_type, related_field):
        """Check one season and, if fully watched, complete it (or report it would).

        Returns (title, outcome_label) for reporting.
        """
        title = str(season)
        season_number = season.item.season_number

        try:
            metadata = providers.services.get_media_metadata(
                metadata_type,
                season.item.media_id,
                season.item.source,
                [season_number],
            )
            max_progress = len(metadata[f"season/{season_number}"]["episodes"])
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: metadata error ({exc})"

        if not season._all_episodes_have_been_watched(max_progress):
            return title, "left alone (not fully watched)"

        if not apply_changes:
            return title, "WOULD COMPLETE"

        try:
            with transaction.atomic():
                self._complete_season(season, related_field)
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, "COMPLETED"

    @staticmethod
    def _complete_season(season, related_field):
        """Mirror Episode.save()'s completion branch for an already-stuck season."""
        season_model = type(season)
        season.status = Status.COMPLETED.value
        bulk_update_with_history([season], season_model, fields=["status"])
        season.create_user_message(
            "was marked as completed automatically.",
            level=UserMessageLevel.SUCCESS,
        )
        getattr(season, related_field)._handle_completed_season(
            season.item.season_number,
        )

    def _print_report(self, results, apply_changes):
        """Print the per-row outcomes and an aggregate summary."""
        if not results:
            self.stdout.write(self.style.WARNING("No In Progress seasons found."))
            return

        mode = "APPLY" if apply_changes else "DRY RUN"
        self.stdout.write(
            self.style.SUCCESS(f"[{mode}] Checked {len(results)} In Progress seasons:"),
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
