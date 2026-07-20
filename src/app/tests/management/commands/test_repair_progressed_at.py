from datetime import UTC, datetime, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from simple_history.utils import bulk_create_with_history

from app.management.commands.repair_progressed_at import MISMATCH_TOLERANCE
from app.models import Anime, Game, Item, MediaTypes, Movie, Sources, Status


class RepairProgressedAtTests(TestCase):
    """Test the repair_progressed_at management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_bug_affected_movie(
        self,
        media_id,
        real_watched_at,
        history_date=None,
    ):
        """Build a Movie exactly as the pre-fix import bug left it.

        The live progressed_at defaults to "now" (construction time) while
        end_date - a plain field every import path sets directly from the
        real source data - correctly carries the real watched date, since
        only progressed_at was ever affected.

        `history_date` lets a test give the row's historical snapshot a
        date that DIFFERS from end_date, to prove end_date (not history
        archaeology) is what the repair actually relies on. Defaults to
        real_watched_at when not given.
        """
        item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="http://example.com/movie.jpg",
        )
        movie = Movie(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            end_date=real_watched_at,
        )
        movie._history_date = history_date or real_watched_at
        bulk_create_with_history([movie], Movie, default_user=self.user)
        return Movie.objects.get(item=item)

    def test_dry_run_reports_without_writing(self):
        """Test dry-run (no --apply) reports WOULD REPAIR but writes nothing."""
        real_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(1, real_watched_at)
        wrong_progressed_at = movie.progressed_at
        self.assertNotEqual(wrong_progressed_at, real_watched_at)

        out = StringIO()
        call_command("repair_progressed_at", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, wrong_progressed_at)
        self.assertIn("WOULD REPAIR", out.getvalue())
        self.assertIn(str(real_watched_at), out.getvalue())

    def test_apply_repairs_a_mismatched_movie_from_end_date(self):
        """Test --apply backfills progressed_at from end_date."""
        real_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(2, real_watched_at)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, real_watched_at)
        self.assertIn("REPAIRED", out.getvalue())
        self.assertIn("from end_date", out.getvalue())

    def test_apply_prefers_end_date_over_a_misleading_history_record(self):
        """Test the real bug this reproduces.

        A row can carry a historical record from an event unrelated to
        "when did I actually watch this" (e.g. a later score edit, or a
        second import attempt) - its date must never be preferred over
        end_date, which is always the real watched date.
        """
        real_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        misleading_history_date = datetime(2024, 6, 17, 15, 51, tzinfo=UTC)
        movie = self._create_bug_affected_movie(
            8,
            real_watched_at,
            history_date=misleading_history_date,
        )

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, real_watched_at)
        self.assertNotEqual(movie.progressed_at, misleading_history_date)

    def test_apply_falls_back_to_history_when_end_date_is_absent(self):
        """Test the history-record fallback path.

        A still-in-progress row has no end_date yet - the only date to
        recover progressed_at from is its historical record.
        """
        item = Item.objects.create(
            media_id="9",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="In Progress Movie",
            image="http://example.com/movie.jpg",
        )
        started_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = Movie(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )
        movie._history_date = started_at
        bulk_create_with_history([movie], Movie, default_user=self.user)
        movie = Movie.objects.get(item=item)
        self.assertIsNone(movie.end_date)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, started_at)
        self.assertIn("from history", out.getvalue())

    def test_apply_leaves_an_already_correct_row_alone(self):
        """Test a row whose progressed_at already matches end_date is untouched."""
        item = Item.objects.create(
            media_id="3",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Correct Movie",
            image="http://example.com/movie.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        original_progressed_at = movie.progressed_at

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, original_progressed_at)
        self.assertNotIn("REPAIRED", out.getvalue())
        self.assertNotIn("WOULD REPAIR", out.getvalue())

    def _create_movie(self, media_id):
        """Build a plain Completed Movie with no end_date set."""
        item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="http://example.com/movie.jpg",
        )
        return Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )

    def test_apply_leaves_a_worst_case_minute_truncated_end_date_alone(self):
        """Test the widened tolerance against a legitimate truncation gap.

        Media.process_progress() sets end_date via
        `timezone.now().replace(second=0, microsecond=0)` when a live
        "increase progress" action auto-completes an item - truncated to
        the minute - while progressed_at keeps full precision from its own
        now() call in the same save(). A real, correctly-completed row can
        legitimately have just under 60 seconds between the two; the
        command must not flag it as mismatched.

        Deterministic worst case: progressed_at pinned at :59.999999 of a
        minute, end_date truncated to the *start* of that same minute - the
        largest gap the real truncation can ever produce. (A naive test
        using whatever second the test happens to run at would only
        exercise a small, time-of-day-dependent gap and could pass even
        under a too-tight tolerance.)
        """
        movie = self._create_movie(11)
        precise_now = movie.progressed_at.replace(second=59, microsecond=999999)
        Movie.objects.filter(pk=movie.pk).update(
            progressed_at=precise_now,
            end_date=precise_now.replace(second=0, microsecond=0),
        )
        movie.refresh_from_db()
        self.assertNotEqual(movie.progressed_at, movie.end_date)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, precise_now)
        self.assertNotIn("REPAIRED", out.getvalue())

    def test_apply_repairs_a_gap_just_over_the_tolerance(self):
        """Test the other side of the boundary.

        A gap just past MISMATCH_TOLERANCE must still be caught and
        repaired, proving the widened tolerance didn't mask the real bug
        it exists to catch.
        """
        movie = self._create_movie(12)
        precise_now = movie.progressed_at
        stale_end_date = precise_now - MISMATCH_TOLERANCE - timedelta(seconds=1)
        Movie.objects.filter(pk=movie.pk).update(end_date=stale_end_date)
        movie.refresh_from_db()

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, stale_end_date)
        self.assertIn("REPAIRED", out.getvalue())

    def test_apply_leaves_a_re_watched_row_alone(self):
        """Test a genuine rewatch is left alone.

        A row genuinely re-watched after the buggy import has a new,
        correct end_date and a matching progressed_at (set by whatever real
        save() recorded the re-watch) - it must not be touched, even though
        its historical record still carries the original, now-superseded
        watched date from the buggy import.

        Constructed directly via .update() rather than by driving a second
        real save() through Media.save()/process_progress(), which makes
        provider-API calls unrelated to what this test checks: the
        command's own comparison logic against the row's *current* state.
        """
        original_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(7, original_watched_at)

        re_watched_at = datetime(2024, 1, 10, 20, 0, tzinfo=UTC)
        Movie.objects.filter(pk=movie.pk).update(
            progressed_at=re_watched_at,
            end_date=re_watched_at,
        )
        movie.refresh_from_db()

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        self.assertEqual(movie.progressed_at, re_watched_at)
        self.assertNotIn("REPAIRED", out.getvalue())

    def test_apply_covers_multiple_media_types(self):
        """Test the command repairs mismatched rows across different models."""
        movie_watched_at = datetime(2019, 5, 4, 11, 27, tzinfo=UTC)
        movie = self._create_bug_affected_movie(4, movie_watched_at)

        game_watched_at = datetime(2020, 3, 1, 9, 0, tzinfo=UTC)
        game_item = Item.objects.create(
            media_id="5",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Bug-Affected Game",
            image="http://example.com/game.jpg",
        )
        game = Game(
            item=game_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=100,
            end_date=game_watched_at,
        )
        game._history_date = game_watched_at
        bulk_create_with_history([game], Game, default_user=self.user)
        game = Game.objects.get(item=game_item)

        anime_watched_at = datetime(2021, 7, 15, 20, 0, tzinfo=UTC)
        anime_item = Item.objects.create(
            media_id="10",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Bug-Affected Anime",
            image="http://example.com/anime.jpg",
        )
        anime = Anime(
            item=anime_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=12,
            end_date=anime_watched_at,
        )
        anime._history_date = anime_watched_at
        bulk_create_with_history([anime], Anime, default_user=self.user)
        anime = Anime.objects.get(item=anime_item)

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        movie.refresh_from_db()
        game.refresh_from_db()
        anime.refresh_from_db()
        self.assertEqual(movie.progressed_at, movie_watched_at)
        self.assertEqual(game.progressed_at, game_watched_at)
        self.assertEqual(anime.progressed_at, anime_watched_at)

    def test_row_with_no_end_date_and_no_history_is_skipped_without_error(self):
        """Test a row with no reliable date at all doesn't crash the run."""
        item = Item.objects.create(
            media_id="6",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="No History Movie",
            image="http://example.com/movie.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        movie.history.all().delete()

        out = StringIO()
        call_command("repair_progressed_at", "--apply", stdout=out)

        self.assertIn("no reliable date found", out.getvalue())
