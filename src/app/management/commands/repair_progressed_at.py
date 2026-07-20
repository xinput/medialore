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

# A normal, non-bug-affected row's progressed_at and its comparison date
# (end_date, or a history record's history_date as fallback) are never
# bit-for-bit equal even when both are "correct":
# - progressed_at vs history_date: each is stamped via its own now() call a
#   few hundred microseconds apart within the same save().
# - progressed_at vs end_date: Media.process_progress() (models.py) sets
#   end_date via `timezone.now().replace(second=0, microsecond=0)` when a
#   live "increase progress" action auto-completes an item - truncated to
#   the minute - while progressed_at keeps full precision from its own,
#   separate now() call in the same save(). A real, correctly-completed row
#   can legitimately have up to ~60 seconds between the two.
# Only flag a row once the two dates diverge by more than this, comfortably
# clearing both kinds of natural drift while still catching the real bug
# (an import-time stamp that's hours/days/years off from the real date).
MISMATCH_TOLERANCE = timedelta(minutes=2)


class Command(BaseCommand):
    """Backfill progressed_at rows stamped with the wrong date.

    Rows were stamped with an import's run time instead of the real
    watched date. Media.progressed_at is a MonitorField that defaults to "now" at
    construction time unless explicitly assigned. Every import integration
    (Yamtrack, Trakt, Simkl, MAL, Kitsu, IMDB, HLTB, Goodreads, AniList)
    parsed the source data's real historical date into `_history_date`
    (used only to backdate the audit-trail snapshot) but never into
    `progressed_at` itself, prior to the fix that added
    `helpers.backdate_media_instance`. TV/Season/AnimeSeries/AnimeSeason are
    unaffected - they compute progressed_at from their episodes' real
    end_date rather than reading the stored field, so they were never
    displaying the wrong value even though the same gap existed underneath.

    This is a one-time backfill for rows already imported before that fix.
    The correct date is recovered per row, preferring the most reliable
    source available:

    1. end_date - a plain DateTimeField every import path sets directly
       from the real source data (e.g. Trakt's watched_at, the Yamtrack
       CSV's own end_date column). It was never subject to the
       progressed_at bug, so where present it's the ground truth.
    2. Falling back to the row's most recent historical record's
       history_date, for rows with no end_date (e.g. a still-in-progress
       item). Using the most recent record (not the earliest) matters for
       a row that's been genuinely touched again since the buggy import -
       comparing against the earliest record would see a mismatch and
       wrongly revert an already-correct row back to its original import
       date. Historical-record archaeology is also the less reliable of
       the two sources: a row can carry more than one history record for
       reasons unrelated to "when did I actually watch this" (a later
       score edit, a second import attempt), so it's used only when
       end_date isn't available at all, never in preference to it.

    Dry-run by default - writes nothing unless --apply is passed. Rows with
    neither an end_date nor a historical record are skipped.

    Caveat - read the dry-run output before applying: end_date is treated
    as authoritative for every row, but it isn't *guaranteed* identical to
    what progressed_at should be on rows the original bug never touched.
    The Yamtrack CSV format carries end_date and progressed_at as two
    separate columns that can legitimately differ, and a manually
    backdated entry (real end_date, edited today) has a correct
    progressed_at of "now" that end_date was never meant to match. Such
    rows will still be normalized to end_date under --apply, since nothing
    in the stored data can distinguish "genuinely divergent" from "bug
    divergent" after the fact. This is why dry-run is the default and why
    the WOULD REPAIR list is worth skimming before passing --apply, not
    just trusting the tool blind.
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

        correct_date, source = self._determine_correct_date(instance)
        if correct_date is None:
            return label, "SKIPPED: no reliable date found"

        if abs(instance.progressed_at - correct_date) <= MISMATCH_TOLERANCE:
            return label, "already correct"

        outcome_detail = f"{instance.progressed_at} -> {correct_date} (from {source})"

        if not apply_changes:
            return label, f"WOULD REPAIR: {outcome_detail}"

        type(instance).objects.filter(pk=instance.pk).update(
            progressed_at=correct_date,
        )
        return label, f"REPAIRED: {outcome_detail}"

    @staticmethod
    def _determine_correct_date(instance):
        """Return (date, source_label), preferring end_date over history.

        See the class docstring for why end_date is the more reliable
        source and history is only a fallback.
        """
        if instance.end_date is not None:
            return instance.end_date, "end_date"

        # HistoricalRecords' default ordering is (-history_date,
        # -history_id), so .first() is the most recent record.
        most_recent = instance.history.first()
        if most_recent is not None:
            return most_recent.history_date, "history"

        return None, None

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
