from django.core.management.base import BaseCommand
from django.db import transaction
from simple_history.utils import bulk_update_with_history

from app import providers
from app.models import (
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Sources,
    Status,
)
from app.providers import anime_mappings


class Command(BaseCommand):
    """Migrate legacy flat Anime rows into AnimeSeries/AnimeSeason/AnimeEpisode.

    Dry-run by default - writes nothing unless --apply is passed. Each row is
    classified independently; anything that doesn't resolve to exactly one
    TVDB season+episode is skipped and reported, never guessed.
    """

    help = (
        "Migrate legacy flat Anime rows into AnimeSeries/AnimeSeason/"
        "AnimeEpisode. Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser):
        """Add the --apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually perform the migration. Without this, dry-run only.",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Run the migration (or its dry-run preview) and print a per-row report."""
        apply_changes = options["apply"]
        mapping_data = anime_mappings.fetch_mapping_data()

        # list() fully materializes the queryset up front - _process_row may
        # delete Anime rows mid-run (via _migrate_row), and iterating the same
        # queryset lazily while deleting from its underlying table is unsafe.
        anime_rows = list(Anime.objects.select_related("item", "user"))
        results = [
            self._process_row(anime, mapping_data, apply_changes)
            for anime in anime_rows
        ]

        self._print_report(results, apply_changes)

    def _process_row(self, anime, mapping_data, apply_changes):
        """Classify and (if --apply) migrate a single Anime row.

        Returns (title, outcome_label) for reporting. A row whose season
        already exists (pre-existing, or claimed by an earlier row in this
        same run) is merged into it - only the episodes it adds that aren't
        already there get created - rather than skipped, since two legacy
        MAL entries mapping to one TVDB season (split-cour sequels, OVAs/
        specials/recaps sharing season 0) is the common case, not an error.
        """
        mal_id = int(anime.item.media_id)
        title = anime.item.title
        classification = anime_mappings.classify_mal_mapping(
            mapping_data,
            mal_id,
            anime.progress,
        )

        if classification.outcome == anime_mappings.NOT_FOUND:
            return title, "SKIPPED: not found"
        if classification.outcome == anime_mappings.NO_CLEAN_CANDIDATE:
            return title, "SKIPPED: no clean candidate"
        if classification.outcome == anime_mappings.MULTIPLE_CLEAN_CANDIDATES:
            return title, "SKIPPED: multiple candidates"

        if not apply_changes:
            preview = self._preview_row(anime, classification)
            return title, self._format_outcome(preview, dry_run=True)

        try:
            with transaction.atomic():
                outcome = self._migrate_row(anime, classification)
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort the run
            return title, f"SKIPPED: error ({exc})"

        return title, self._format_outcome(outcome, dry_run=False)

    @staticmethod
    def _format_outcome(outcome, dry_run):
        """Format a (created_season, episodes_added) outcome into a report label."""
        created_season, episodes_added = outcome
        verb = "WOULD MIGRATE" if dry_run else "MIGRATED"
        if created_season:
            return verb

        merge_verb = "WOULD MERGE" if dry_run else "MERGED"
        if episodes_added == 0:
            return f"{merge_verb} (no new episodes - fully redundant)"
        plural = "" if episodes_added == 1 else "s"
        return f"{merge_verb} (+{episodes_added} episode{plural} into existing season)"

    @staticmethod
    def _missing_episode_numbers(
        existing_episode_numbers,
        season_number,
        episode_number,
    ):
        """Return which episode numbers still need creating for this row's target.

        Season 0 (specials/OVAs) is a flat catalog of independent entries,
        not sequential progress - episode_number there means "this one
        specific special", not "watched up through here". Every other
        season's episode_number is cumulative progress, so any number up to
        it that's missing (e.g. from an earlier-processed split-cour
        sibling) gets filled in.
        """
        if season_number == 0:
            if episode_number in existing_episode_numbers:
                return []
            return [episode_number]
        return [
            n for n in range(1, episode_number + 1) if n not in existing_episode_numbers
        ]

    def _preview_row(self, anime, classification):
        """Read-only preview of what _migrate_row would do.

        No writes or network calls.
        """
        season = AnimeSeason.objects.filter(
            related_series__user=anime.user,
            related_series__item__media_id=str(classification.tvdb_id),
            related_series__item__media_type=MediaTypes.ANIME_SERIES.value,
            related_series__item__source=Sources.TVDB.value,
            item__season_number=classification.season_number,
        ).first()

        if season is None:
            return True, len(
                self._missing_episode_numbers(
                    set(),
                    classification.season_number,
                    classification.episode_number,
                ),
            )

        existing = set(season.episodes.values_list("item__episode_number", flat=True))
        missing = self._missing_episode_numbers(
            existing,
            classification.season_number,
            classification.episode_number,
        )
        return False, len(missing)

    def _migrate_row(self, anime, classification):
        """Create the new rows and delete the legacy row.

        Runs inside the caller's transaction. Returns
        (created_season, episodes_added) for reporting.
        """
        tvdb_id = classification.tvdb_id
        season_number = classification.season_number
        episode_number = classification.episode_number

        series = self._get_or_create_series(anime, tvdb_id)
        season, season_metadata, created_season = self._get_or_create_season(
            anime,
            series,
            tvdb_id,
            season_number,
        )

        existing_episode_numbers = set(
            season.episodes.values_list("item__episode_number", flat=True),
        )
        missing = self._missing_episode_numbers(
            existing_episode_numbers,
            season_number,
            episode_number,
        )

        for index, episode_n in enumerate(missing):
            item = season.get_episode_item(episode_n, season_metadata)
            # A season's start date is its earliest episode date, so the first
            # episode carries the legacy start_date and the rest its end_date.
            watched = anime.end_date
            if index == 0 and len(missing) > 1 and anime.start_date:
                watched = anime.start_date
            episode = AnimeEpisode(
                related_season=season,
                item=item,
                end_date=watched,
            )
            AnimeEpisode.save_base(episode)

        if not created_season:
            self._merge_rating_and_notes(season, anime)

        self._apply_series_status_rollup(series, anime.status)

        anime.delete()

        return created_season, len(missing)

    @staticmethod
    def _merge_rating_and_notes(season, anime):
        """Keep a merged legacy row's score and notes instead of dropping them.

        The season keeps its own score and status; the legacy score only fills
        an empty one. Legacy notes are appended, so nothing is lost.
        """
        fields = []
        if season.score is None and anime.score is not None:
            season.score = anime.score
            fields.append("score")
        notes = (anime.notes or "").strip()
        if notes and notes not in (season.notes or ""):
            season.notes = f"{season.notes}\n\n{notes}" if season.notes else notes
            fields.append("notes")
        if fields:
            bulk_update_with_history([season], AnimeSeason, fields=fields)

    @staticmethod
    def _get_or_create_series(anime, tvdb_id):
        """Get or create the AnimeSeries for this user+TVDB series.

        Mirrors AnimeSeason.get_series()'s get-or-create pattern, including its
        use of save_base() to skip AnimeSeries.save()'s own status-cascade.
        """
        try:
            return AnimeSeries.objects.get(
                user=anime.user,
                item__media_id=str(tvdb_id),
                item__media_type=MediaTypes.ANIME_SERIES.value,
                item__source=Sources.TVDB.value,
            )
        except AnimeSeries.DoesNotExist:
            series_metadata = providers.services.get_media_metadata(
                MediaTypes.ANIME_SERIES.value,
                str(tvdb_id),
                Sources.TVDB.value,
            )
            item, _ = Item.objects.get_or_create(
                media_id=str(tvdb_id),
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SERIES.value,
                defaults={
                    "title": series_metadata["title"],
                    "image": series_metadata["image"],
                },
            )
            series = AnimeSeries(
                item=item,
                user=anime.user,
                status=anime.status,
                score=None,
                notes="",
            )
            AnimeSeries.save_base(series)
            return series

    @staticmethod
    def _get_or_create_season(anime, series, tvdb_id, season_number):
        """Get or create the AnimeSeason, returning (season, season_metadata, created).

        The season metadata fetch always happens (even when the season already
        exists) because the episode-creation step needs season_metadata's
        "episodes" list either way.

        score/notes/status are set when the season is newly created. When a
        second legacy row merges into an existing season, the season keeps its
        status and score; _merge_rating_and_notes fills an empty score and
        appends the legacy notes.
        """
        series_with_seasons_metadata = providers.services.get_media_metadata(
            "anime_series_with_seasons",
            str(tvdb_id),
            Sources.TVDB.value,
            [season_number],
        )
        season_metadata = series_with_seasons_metadata[f"season/{season_number}"]

        season_item, _ = Item.objects.get_or_create(
            media_id=str(tvdb_id),
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=season_number,
            defaults={
                "title": season_metadata["title"],
                "image": season_metadata["image"],
            },
        )

        try:
            season = AnimeSeason.objects.get(related_series=series, item=season_item)
            created = False
        except AnimeSeason.DoesNotExist:
            season = AnimeSeason(
                item=season_item,
                related_series=series,
                user=anime.user,
                status=anime.status,
                score=anime.score,
                notes=anime.notes,
            )
            AnimeSeason.save_base(season)
            created = True

        return season, season_metadata, created

    @staticmethod
    def _apply_series_status_rollup(series, legacy_status):
        """Recompute the series' status from all its seasons and persist if changed."""
        season_statuses = list(
            AnimeSeason.objects.filter(related_series=series).values_list(
                "status",
                flat=True,
            ),
        )

        if all(status == Status.COMPLETED.value for status in season_statuses):
            rollup_status = Status.COMPLETED.value
        elif any(
            status in (Status.IN_PROGRESS.value, Status.COMPLETED.value)
            for status in season_statuses
        ):
            rollup_status = Status.IN_PROGRESS.value
        else:
            rollup_status = legacy_status

        if series.status != rollup_status:
            series.status = rollup_status
            bulk_update_with_history([series], AnimeSeries, fields=["status"])

    def _print_report(self, results, apply_changes):
        """Print the per-row outcomes and an aggregate summary."""
        if not results:
            self.stdout.write(self.style.WARNING("No Anime rows found."))
            return

        mode = "APPLY" if apply_changes else "DRY RUN"
        self.stdout.write(
            self.style.SUCCESS(f"[{mode}] Processed {len(results)} Anime rows:"),
        )
        for title, outcome in results:
            self.stdout.write(f"  - {title}: {outcome}")

        # Group by the outcome's verb (e.g. "MERGED"), not its exact text -
        # MERGED/WOULD MERGE lines carry a per-row episode count that would
        # otherwise make every distinct count its own summary line.
        summary = {}
        for _title, outcome in results:
            bucket = outcome.split(" (")[0]
            summary[bucket] = summary.get(bucket, 0) + 1

        self.stdout.write("\nSummary:")
        for outcome, count in sorted(summary.items()):
            self.stdout.write(f"  {outcome}: {count}")
