from datetime import UTC, datetime
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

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


def _get_media_metadata_side_effect(
    media_type,
    media_id,
    source,  # noqa: ARG001
    season_numbers=None,
    episode_number=None,  # noqa: ARG001
):
    """Fake get_media_metadata covering exactly what the migration command needs."""
    if media_type == MediaTypes.ANIME_SERIES.value:
        return {
            "title": f"Series {media_id}",
            "image": "http://example.com/series.jpg",
        }

    season_number = season_numbers[0]
    return {
        f"season/{season_number}": {
            "title": f"Series {media_id} Season {season_number}",
            "image": "http://example.com/season.jpg",
            "episodes": [
                {
                    "episode_number": n,
                    "title": f"Episode {n}",
                    "image": "http://example.com/ep.jpg",
                }
                for n in range(1, 30)
            ],
        },
    }


def _flaky_get_media_metadata_side_effect(
    media_type,
    media_id,
    source,
    season_numbers=None,
    episode_number=None,
):
    """Like _get_media_metadata_side_effect, but raises for media_id "500"."""
    if media_id == "500":
        msg = "boom"
        raise RuntimeError(msg)
    return _get_media_metadata_side_effect(
        media_type,
        media_id,
        source,
        season_numbers,
        episode_number,
    )


class MigrateAnimeToSeriesTests(TestCase):
    """Test the migrate_anime_to_series management command."""

    def setUp(self):
        """Create a user for every test."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def _create_anime(self, mal_id, title, progress, **kwargs):
        """Create a legacy Anime row, mocking the network call its save() triggers."""
        item = Item.objects.create(
            media_id=str(mal_id),
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title=title,
        )
        defaults = {
            "status": Status.IN_PROGRESS.value,
            "score": None,
            "notes": "",
            "end_date": None,
        }
        defaults.update(kwargs)
        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"max_progress": 9999}
            return Anime.objects.create(
                item=item,
                user=self.user,
                progress=progress,
                **defaults,
            )

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_dry_run_writes_nothing(self, mock_fetch, mock_get_metadata):
        """Test dry-run (no --apply) performs zero database writes or provider calls."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        self._create_anime(100, "Clean Show", progress=9)

        out = StringIO()
        call_command("migrate_anime_to_series", stdout=out)

        self.assertEqual(Anime.objects.count(), 1)
        self.assertEqual(AnimeSeries.objects.count(), 0)
        self.assertIn("WOULD MIGRATE", out.getvalue())
        mock_get_metadata.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_migrates_a_clean_row(self, mock_fetch, mock_get_metadata):
        """Test --apply creates Series/Season/Episodes and deletes the legacy row."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        end_date = datetime(2024, 1, 1, tzinfo=UTC)
        self._create_anime(
            100,
            "Clean Show",
            progress=9,
            status=Status.IN_PROGRESS.value,
            score=8,
            notes="great show",
            end_date=end_date,
        )

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 0)
        series = AnimeSeries.objects.get(item__media_id="500")
        season = AnimeSeason.objects.get(related_series=series, item__season_number=1)
        self.assertEqual(season.score, 8)
        self.assertEqual(season.notes, "great show")
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        episodes = AnimeEpisode.objects.filter(related_season=season)
        self.assertEqual(episodes.count(), 9)
        for episode in episodes:
            self.assertEqual(episode.end_date, end_date)
        self.assertIn("MIGRATED", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_progress_zero_creates_season_with_no_episodes(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test a never-started (progress=0) row migrates a season with zero episodes."""  # noqa: E501, W505
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        self._create_anime(
            100,
            "Planning Show",
            progress=0,
            status=Status.PLANNING.value,
        )

        call_command("migrate_anime_to_series", "--apply", stdout=StringIO())

        season = AnimeSeason.objects.get(item__media_id="500")
        self.assertEqual(AnimeEpisode.objects.filter(related_season=season).count(), 0)
        self.assertEqual(season.status, Status.PLANNING.value)

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_not_found_row_skips_with_no_writes(self, mock_fetch, mock_get_metadata):
        """Test a MAL id with no AniBridge mapping skips, writes nothing."""
        mock_fetch.return_value = {}
        self._create_anime(999, "Untracked Show", progress=1)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 1)
        self.assertEqual(AnimeSeries.objects.count(), 0)
        self.assertIn("SKIPPED: not found", out.getvalue())
        mock_get_metadata.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_no_clean_candidate_row_skips_with_no_writes(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test a progress count outside every candidate's range skips, writes nothing."""  # noqa: E501, W505
        mock_fetch.return_value = {"tvdb_show:500:s17": {"mal:200": {"14-26": "1-13"}}}
        self._create_anime(200, "Ambiguous Show", progress=999)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 1)
        self.assertEqual(AnimeSeries.objects.count(), 0)
        self.assertIn("SKIPPED: no clean candidate", out.getvalue())
        mock_get_metadata.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_multiple_clean_candidates_row_skips_with_no_writes(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test a MAL id with two equally-valid TVDB candidates skips, writes nothing."""  # noqa: E501, W505
        mock_fetch.return_value = {
            "tvdb_show:500:s1": {"mal:300": {"1-10": "1-10"}},
            "tvdb_show:600:s1": {"mal:300": {"1-10": "1-10"}},
        }
        self._create_anime(300, "Split Show", progress=5)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 1)
        self.assertEqual(AnimeSeries.objects.count(), 0)
        self.assertIn("SKIPPED: multiple candidates", out.getvalue())
        mock_get_metadata.assert_not_called()

    def _create_existing_season(
        self,
        tvdb_id,
        season_number,
        episode_numbers,
        series_title="Existing Series",
    ):
        """Create an AnimeSeries/AnimeSeason with the given pre-existing episodes.

        Uses plain .objects.create() (not save_base()) like an organically
        created season would - safe here because _get_media_metadata_side_effect
        is already patched in by every caller of this helper.
        """
        series_item, _ = Item.objects.get_or_create(
            media_id=str(tvdb_id),
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            defaults={"title": series_title, "image": "http://example.com/series.jpg"},
        )
        series, _ = AnimeSeries.objects.get_or_create(
            item=series_item,
            user=self.user,
            defaults={"status": Status.IN_PROGRESS.value},
        )
        season_item, _ = Item.objects.get_or_create(
            media_id=str(tvdb_id),
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=season_number,
            defaults={"title": series_title, "image": "http://example.com/season.jpg"},
        )
        season, _ = AnimeSeason.objects.get_or_create(
            item=season_item,
            related_series=series,
            defaults={"user": self.user, "status": Status.IN_PROGRESS.value},
        )
        for episode_number in episode_numbers:
            episode_item = Item.objects.create(
                media_id=str(tvdb_id),
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_EPISODE.value,
                season_number=season_number,
                episode_number=episode_number,
                title=series_title,
                image="http://example.com/ep.jpg",
            )
            AnimeEpisode.objects.create(related_season=season, item=episode_item)
        return series, season

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_merges_gap_fill_into_existing_season(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test a row whose season already has episode 1 gets the missing 2-9 added."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        _series, season = self._create_existing_season(500, 1, [1])

        self._create_anime(
            100,
            "Clean Show",
            progress=9,
            score=8,
            notes="second cour",
        )

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 0)
        self.assertEqual(AnimeEpisode.objects.filter(related_season=season).count(), 9)
        season.refresh_from_db()
        # The legacy score fills the empty season score, the notes are kept.
        self.assertEqual(season.score, 8)
        self.assertEqual(season.notes, "second cour")
        self.assertIn("MERGED (+8 episodes into existing season)", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_merge_keeps_season_score_and_appends_notes(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """An existing season score wins; legacy notes are appended, not lost."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        _series, season = self._create_existing_season(500, 1, [1])
        season.score = 6
        season.notes = "first cour"
        season.save()

        self._create_anime(100, "Clean Show", progress=9, score=9, notes="second cour")
        call_command("migrate_anime_to_series", "--apply", stdout=StringIO())

        season.refresh_from_db()
        self.assertEqual(season.score, 6)
        self.assertEqual(season.notes, "first cour\n\nsecond cour")

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_keeps_start_date(self, mock_fetch, mock_get_metadata):
        """The first episode carries the legacy start_date, so the season keeps it."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        start_date = datetime(2023, 10, 1, tzinfo=UTC)
        end_date = datetime(2024, 1, 1, tzinfo=UTC)
        self._create_anime(
            100, "Clean Show", progress=9, start_date=start_date, end_date=end_date
        )

        call_command("migrate_anime_to_series", "--apply", stdout=StringIO())

        season = AnimeSeason.objects.get(item__season_number=1)
        self.assertEqual(season.start_date, start_date)
        self.assertEqual(season.end_date, end_date)

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_season_zero_merge_adds_only_the_specific_episode(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test season 0 (specials) only adds the one specific episode, not a range."""
        mock_fetch.return_value = {"tvdb_show:500:s0": {"mal:100": {"9-9": "1-1"}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        _series, season = self._create_existing_season(500, 0, [7])

        self._create_anime(100, "Some Special", progress=1)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 0)
        episode_numbers = set(
            AnimeEpisode.objects.filter(related_season=season).values_list(
                "item__episode_number",
                flat=True,
            ),
        )
        self.assertEqual(episode_numbers, {7, 9})
        self.assertIn("MERGED (+1 episode into existing season)", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_apply_season_zero_merge_redundant_when_episode_already_present(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test season 0 merge adds nothing when the specific episode already exists."""
        mock_fetch.return_value = {"tvdb_show:500:s0": {"mal:100": {"7-7": "1-1"}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        _series, season = self._create_existing_season(500, 0, [7])

        self._create_anime(100, "Duplicate Special", progress=1)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.count(), 0)
        self.assertEqual(AnimeEpisode.objects.filter(related_season=season).count(), 1)
        self.assertIn("MERGED (no new episodes - fully redundant)", out.getvalue())

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_dry_run_previews_merge_into_existing_season(
        self,
        mock_fetch,
        mock_get_metadata,
    ):
        """Test dry-run reports WOULD MERGE with no writes or provider calls."""
        mock_fetch.return_value = {"tvdb_show:500:s1": {"mal:100": {}}}
        mock_get_metadata.side_effect = _get_media_metadata_side_effect
        self._create_existing_season(500, 1, [1])
        self._create_anime(100, "Clean Show", progress=9)
        mock_get_metadata.reset_mock()  # fixture setup itself calls it - only the
        # command's own behavior matters for the assert_not_called() below.

        out = StringIO()
        call_command("migrate_anime_to_series", stdout=out)

        self.assertEqual(Anime.objects.count(), 1)
        self.assertIn("WOULD MERGE (+8 episodes into existing season)", out.getvalue())
        mock_get_metadata.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_one_row_error_does_not_block_other_rows(
        self, mock_fetch, mock_get_metadata
    ):
        """Test an exception migrating one row doesn't abort or corrupt other rows."""
        mock_fetch.return_value = {
            "tvdb_show:500:s1": {"mal:100": {}},
            "tvdb_show:600:s1": {"mal:200": {}},
        }
        mock_get_metadata.side_effect = _flaky_get_media_metadata_side_effect
        self._create_anime(100, "Flaky Show", progress=9)
        self._create_anime(200, "Healthy Show", progress=5)

        out = StringIO()
        call_command("migrate_anime_to_series", "--apply", stdout=out)

        self.assertEqual(Anime.objects.filter(item__media_id="100").count(), 1)
        self.assertEqual(Anime.objects.filter(item__media_id="200").count(), 0)
        self.assertEqual(AnimeSeries.objects.filter(item__media_id="600").count(), 1)
        self.assertIn("SKIPPED: error (boom)", out.getvalue())
        self.assertIn("MIGRATED", out.getvalue())
