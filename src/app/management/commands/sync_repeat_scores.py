from django.apps import apps
from django.core.management.base import BaseCommand

from app.models import MEDIA_TYPES_WITH_COMPUTED_DATES, MediaTypes

MIN_REPEATS_TO_COMPARE = 2

SCORED_MEDIA_TYPES = [
    MediaTypes.MOVIE.value,
    MediaTypes.TV.value,
    MediaTypes.SEASON.value,
    MediaTypes.ANIME.value,
    MediaTypes.ANIME_SERIES.value,
    MediaTypes.ANIME_SEASON.value,
    MediaTypes.MANGA.value,
    MediaTypes.GAME.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC.value,
    MediaTypes.BOARDGAME.value,
]


class Command(BaseCommand):
    """Reconcile score across repeat rows of the same user+item.

    Score used to be independent per repeat row (one row per rewatch), so a
    user could end up rating one watch-through and not another of the same
    movie/show - `Media.save()` now propagates score to every repeat going
    forward (sync_score_to_repeats), but existing rows with mismatched
    scores need a one-time backfill. For each user+item group with more
    than one distinct score, picks the score from the most current repeat
    (same end_date-desc-nulls-first/created_at-desc ordering used
    everywhere else to mean "current repeat") and applies it to every row
    in the group.

    Dry-run by default - writes nothing unless --apply is passed.
    """

    help = (
        "Reconcile mismatched scores across repeat rows of the same "
        "user+item. Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the sync. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Report (or apply) score reconciliation for every scored media type."""
        apply_changes = options["apply"]
        total_groups = 0
        total_rows = 0

        for media_type in SCORED_MEDIA_TYPES:
            model = apps.get_model(app_label="app", model_name=media_type)
            has_end_date = media_type not in MEDIA_TYPES_WITH_COMPUTED_DATES
            groups_touched, rows_touched = self._sync_model(
                model,
                apply_changes,
                has_end_date,
            )
            if groups_touched:
                self.stdout.write(
                    f"{media_type}: {groups_touched} item(s) with mismatched "
                    f"scores, {rows_touched} row(s) to update",
                )
            total_groups += groups_touched
            total_rows += rows_touched

        self.stdout.write("\nSummary:")
        self.stdout.write(f"  Items with mismatched scores: {total_groups}")
        self.stdout.write(f"  Rows to update: {total_rows}")
        if not apply_changes:
            self.stdout.write("  (dry-run - pass --apply to write)")

    def _sync_model(self, model, apply_changes, has_end_date):
        """Reconcile score across repeats for one media model.

        Returns (groups_touched, rows_touched).
        """
        fields = ["id", "user_id", "item_id", "score", "created_at"]
        if has_end_date:
            fields.append("end_date")
        rows = model.objects.order_by("user_id", "item_id").values(*fields)

        groups = {}
        for row in rows:
            groups.setdefault((row["user_id"], row["item_id"]), []).append(row)

        groups_touched = 0
        rows_touched = 0

        for group_rows in groups.values():
            if len(group_rows) < MIN_REPEATS_TO_COMPARE:
                continue

            scores = {row["score"] for row in group_rows}
            if len(scores) < MIN_REPEATS_TO_COMPARE:
                continue

            # "Most current repeat" first: for models with a real end_date
            # column, NULL (still active) sorts ahead of any completed
            # repeat, then most recent end_date, then most recently created -
            # mirrors get_media_list's row_number ordering. TV/Season/
            # AnimeSeries/AnimeSeason have no stored end_date (computed from
            # episodes), so fall back to created_at desc only, same as
            # get_media_list does for those types.
            if has_end_date:
                group_rows.sort(
                    key=lambda row: (
                        row["end_date"] is not None,
                        -row["end_date"].timestamp() if row["end_date"] else 0,
                        -row["created_at"].timestamp(),
                    ),
                )
            else:
                group_rows.sort(key=lambda row: -row["created_at"].timestamp())

            canonical_score = next(
                (row["score"] for row in group_rows if row["score"] is not None),
                None,
            )

            mismatched_ids = [
                row["id"] for row in group_rows if row["score"] != canonical_score
            ]
            if not mismatched_ids:
                continue

            groups_touched += 1
            rows_touched += len(mismatched_ids)

            if apply_changes:
                model.objects.filter(id__in=mismatched_ids).update(
                    score=canonical_score,
                )

        return groups_touched, rows_touched
