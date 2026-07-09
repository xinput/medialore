from datetime import UTC, datetime
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from app.models import (
    TV,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
)


def _tv_metadata_side_effect(
    media_type,  # noqa: ARG001
    media_id,  # noqa: ARG001
    source,  # noqa: ARG001
    season_numbers=None,
    episode_number=None,  # noqa: ARG001
    total_episodes=3,
):
    """Fake get_media_metadata covering both call shapes the command's cascade uses.

    The command's own season/N lookup (called with season_numbers), and
    _start_next_available_season's "what seasons exist" lookup (called with
    no season_numbers at all).
    """
    season_number = season_numbers[0] if season_numbers else 1
    return {
        "related": {"seasons": [{"season_number": 1}]},
        f"season/{season_number}": {
            "episodes": [
                {"episode_number": n} for n in range(1, total_episodes + 1)
            ],
        },
    }


def _anime_metadata_side_effect(
    media_type,  # noqa: ARG001
    media_id,  # noqa: ARG001
    source,  # noqa: ARG001
    season_numbers=None,
    episode_number=None,  # noqa: ARG001
    total_episodes=3,
):
    """Fake get_media_metadata covering both call shapes the command's cascade uses.

    See _tv_metadata_side_effect.
    """
    season_number = season_numbers[0] if season_numbers else 1
    return {
        "related": {"seasons": [{"season_number": 1}]},
        f"season/{season_number}": {
            "episodes": [
                {"episode_number": n} for n in range(1, total_episodes + 1)
            ],
        },
    }


class ReconcileStuckSeasonCompletionTests(TestCase):
    """Test the reconcile_stuck_season_completion management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_stuck_tv_season(self, media_id, watched_episode_numbers):
        """Build a TV show + In Progress Season with the given watched episodes.

        Episode rows are inserted via save_base to bypass Episode.save()'s own
        completion side effects - the whole point is to build a season stuck
        in the pre-fix state, as if its episodes were watched/imported before
        the completion fix existed.
        """
        with patch("app.models.providers.services.get_media_metadata") as mock_meta:
            mock_meta.return_value = {"related": {"seasons": []}}
            tv_item = Item.objects.create(
                media_id=str(media_id),
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title=f"Show {media_id}",
                image="http://example.com/tv.jpg",
            )
            tv = TV.objects.create(
                item=tv_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

        season_item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title=f"Show {media_id}",
            image="http://example.com/season.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )

        for n in watched_episode_numbers:
            episode_item = Item.objects.create(
                media_id=str(media_id),
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Show {media_id} Episode {n}",
                image="http://example.com/ep.jpg",
                season_number=1,
                episode_number=n,
            )
            Episode.save_base(
                Episode(
                    item=episode_item,
                    related_season=season,
                    end_date=datetime(2024, 1, n, tzinfo=UTC),
                ),
            )

        return tv, season

    def _create_stuck_anime_season(self, media_id, watched_episode_numbers):
        """Build an AnimeSeries + In Progress AnimeSeason, mirroring the TV helper."""
        with patch("app.models.providers.services.get_media_metadata") as mock_meta:
            mock_meta.return_value = {"related": {"seasons": []}}
            series_item = Item.objects.create(
                media_id=str(media_id),
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SERIES.value,
                title=f"Anime {media_id}",
                image="http://example.com/series.jpg",
            )
            series = AnimeSeries.objects.create(
                item=series_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

        season_item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title=f"Anime {media_id}",
            image="http://example.com/season.jpg",
            season_number=1,
        )
        season = AnimeSeason.objects.create(
            item=season_item,
            user=self.user,
            related_series=series,
            status=Status.IN_PROGRESS.value,
        )

        for n in watched_episode_numbers:
            episode_item = Item.objects.create(
                media_id=str(media_id),
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_EPISODE.value,
                title=f"Anime {media_id} Episode {n}",
                image="http://example.com/ep.jpg",
                season_number=1,
                episode_number=n,
            )
            AnimeEpisode.save_base(
                AnimeEpisode(
                    item=episode_item,
                    related_season=season,
                    end_date=datetime(2024, 1, n, tzinfo=UTC),
                ),
            )

        return series, season

    @patch("app.providers.services.get_media_metadata")
    def test_dry_run_reports_without_writing(self, mock_get_metadata):
        """Test dry-run (no --apply) reports WOULD COMPLETE but writes nothing."""
        mock_get_metadata.side_effect = _tv_metadata_side_effect
        _tv, season = self._create_stuck_tv_season(100, [1, 2, 3])

        out = StringIO()
        call_command("reconcile_stuck_season_completion", stdout=out)

        season.refresh_from_db()
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        self.assertIn("WOULD COMPLETE", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    def test_apply_completes_a_fully_watched_stuck_season(self, mock_get_metadata):
        """Test --apply flips a fully-watched In Progress season to Completed."""
        mock_get_metadata.side_effect = _tv_metadata_side_effect
        tv, season = self._create_stuck_tv_season(100, [1, 2, 3])

        out = StringIO()
        call_command("reconcile_stuck_season_completion", "--apply", stdout=out)

        season.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertIn("COMPLETED", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    def test_apply_leaves_partially_watched_season_alone(self, mock_get_metadata):
        """Test a season that's genuinely not fully watched is left In Progress."""
        mock_get_metadata.side_effect = _tv_metadata_side_effect
        _tv, season = self._create_stuck_tv_season(100, [1, 2])

        out = StringIO()
        call_command("reconcile_stuck_season_completion", "--apply", stdout=out)

        season.refresh_from_db()
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        self.assertIn("left alone", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    def test_apply_completes_a_fully_watched_stuck_anime_season(
        self,
        mock_get_metadata,
    ):
        """Test --apply also fixes stuck AnimeSeason rows, not just Season."""
        mock_get_metadata.side_effect = _anime_metadata_side_effect
        series, season = self._create_stuck_anime_season(500, [1, 2, 3])

        out = StringIO()
        call_command("reconcile_stuck_season_completion", "--apply", stdout=out)

        season.refresh_from_db()
        series.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)

    @patch("app.providers.services.get_media_metadata")
    def test_apply_skips_row_on_metadata_error_without_aborting_run(
        self,
        mock_get_metadata,
    ):
        """Test a provider error on one row is reported and skipped, not fatal."""

        def flaky_side_effect(*args, **kwargs):
            if args[1] == "500":
                msg = "boom"
                raise RuntimeError(msg)
            return _tv_metadata_side_effect(*args, **kwargs)

        mock_get_metadata.side_effect = flaky_side_effect
        _tv1, broken_season = self._create_stuck_tv_season(500, [1, 2, 3])
        _tv2, good_season = self._create_stuck_tv_season(600, [1, 2, 3])

        out = StringIO()
        call_command("reconcile_stuck_season_completion", "--apply", stdout=out)

        broken_season.refresh_from_db()
        good_season.refresh_from_db()
        self.assertEqual(broken_season.status, Status.IN_PROGRESS.value)
        self.assertEqual(good_season.status, Status.COMPLETED.value)
        self.assertIn("SKIPPED: metadata error", out.getvalue())
