from datetime import timedelta

from django.apps import apps
from django.core.management.base import BaseCommand

from integrations.imports.helpers import MEDIA_TYPES_WITH_STORED_PROGRESSED_AT

# Derived from the same frozenset the import fix uses, so the two can never
# drift apart again (a media type present in one but not the other silently
# skips real fixing/repair for that type).
REPAIRABLE_MODELS = [
    apps.get_model(app_label="app", model_name=media_type)
    for media_type in MEDIA_TYPES_WITH_STORED_PROGRESSED_AT
]

# A normal, non-bug-affected row's progressed_at and its most recent history
# record's history_date are each set via their own now() call a few hundred
# microseconds apart in the same save() - never bit-for-bit equal. Only flag
# a row once the two dates diverge by more than this, which comfortably
# clears that natural drift while still catching the real bug (an import-time
# stamp that's hours/days/years off from the real watched date).
MISMATCH_TOLERANCE = timedelta(seconds=5)


class Command(BaseCommand):
    """Backfill progressed_at rows stamped with an import's run time instead of the real watched date.

    Media.progressed_at is a MonitorField that defaults to "now" at
    construction time unless explicitly assigned. Every import integration
    (Yamtrack, Trakt, Simkl, MAL, Kitsu, IMDB, HLTB, Goodreads, AniList)
    parsed the source data's real historical date into `_history_date`
    (used only to backdate the audit-trail snapshot) but never into
    `progressed_at` itself, prior to the fix that added
    `helpers.backdate_media_instance`. TV/Season/AnimeSeries/AnimeSeason are
    unaffected - they compute progressed_at from their episodes' real
    end_date rather than reading the stored field, so they were never
    displaying the wrong value even though the same gap existed underneath.

    This is a one-time backfill for rows already imported before that fix:
    for each row whose stored progressed_at doesn't match its own most
    recent historical record's history_date (which *was* honoring the real
    date all along, since `_history_date` was never dropped, only never
    copied to the live field), progressed_at is set to that history_date.
    Using the most recent record (not the earliest) matters for a row
    that's been genuinely touched again since the buggy import - a later
    real save() already set progressed_at correctly and created a second,
    more recent history record to match; comparing against the earliest
    record instead would see a mismatch and wrongly revert a correct row
    back to its original import date.

    Dry-run by default - writes nothing unless --apply is passed. Rows with
    no historical records (nothing to recover a date from) are skipped.
    """

    help = (
        "Backfill progressed_at rows stamped with an import's run time "
        "instead of the real watched date. Dry-run by default; pass "
        "--apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually repair the mismatched rows. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Scan every repairable media type and fix mismatched progressed_at."""
        apply_changes = options["apply"]

        results = []
        for model in REPAIRABLE_MODELS:
            results += [
                self._process_instance(instance, apply_changes)
                for instance in model.objects.select_related("item").iterator()
            ]

        self._print_report(results, apply_changes)

    def _process_instance(self, instance, apply_changes):
        """Check one row and, if mismatched, repair it (or report it would).

        Returns (label, outcome) for reporting.
        """
        label = f"{type(instance).__name__} #{instance.pk} ({instance.item})"

        # HistoricalRecords' default ordering is (-history_date, -history_id),
        # so .first() is the most recent record - see the class docstring for
        # why that (not the earliest) is the correct date to compare against.
        most_recent = instance.history.first()
        if most_recent is None:
            return label, "SKIPPED: no historical record"

        correct_date = most_recent.history_date
        if abs(instance.progressed_at - correct_date) <= MISMATCH_TOLERANCE:
            return label, "already correct"

        outcome_detail = f"{instance.progressed_at} -> {correct_date}"

        if not apply_changes:
            return label, f"WOULD REPAIR: {outcome_detail}"

        type(instance).objects.filter(pk=instance.pk).update(
            progressed_at=correct_date,
        )
        return label, f"REPAIRED: {outcome_detail}"

    def _print_report(self, results, apply_changes):
        """Print the per-row outcomes and an aggregate summary."""
        if not results:
            self.stdout.write(self.style.WARNING("No repairable rows found."))
            return

        mode = "APPLY" if apply_changes else "DRY RUN"
        self.stdout.write(
            self.style.SUCCESS(f"[{mode}] Checked {len(results)} row(s):"),
        )
        for label, outcome in results:
            if outcome != "already correct":
                self.stdout.write(f"  - {label}: {outcome}")

        summary = {}
        for _label, outcome in results:
            bucket = outcome.split(":")[0]
            summary[bucket] = summary.get(bucket, 0) + 1

        self.stdout.write("\nSummary:")
        for outcome, count in sorted(summary.items()):
            self.stdout.write(f"  {outcome}: {count}")
