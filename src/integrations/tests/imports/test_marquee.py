from unittest.mock import patch

from django.test import SimpleTestCase

from app.models import MediaTypes, Sources, Status
from app.providers.services import ProviderAPIError
from integrations.imports.marquee import convert_marquee_export


def _export(**overrides):
    data = {
        "movies": [],
        "shows": [],
        "episodes": [],
        "watchHistory": [],
        "watchlist": [],
        "ratings": [],
    }
    data.update(overrides)
    return data


class MovieConversionTests(SimpleTestCase):
    """Tests for movie row generation in convert_marquee_export."""

    def test_movie_watched_once(self):
        """A single watch event produces one Completed row."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["media_id"], 603)
        self.assertEqual(row["source"], Sources.TMDB.value)
        self.assertEqual(row["media_type"], MediaTypes.MOVIE.value)
        self.assertEqual(row["status"], Status.COMPLETED.value)
        self.assertEqual(row["end_date"], "2026-01-01T20:00:00.000Z")
        self.assertEqual(row["progressed_at"], "2026-01-01T20:00:00.000Z")

    def test_movie_watched_twice_produces_two_rows_oldest_first(self):
        """Two watch events produce two rows ordered oldest watch first."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            watchHistory=[
                {
                    "id": "wh2",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-02-01T20:00:00.000Z",
                    "source": "plex",
                },
                {
                    "id": "wh1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["end_date"], "2026-01-01T20:00:00.000Z")
        self.assertEqual(rows[1]["end_date"], "2026-02-01T20:00:00.000Z")

    def test_movie_watchlist_only(self):
        """A watchlist-only movie produces a Planning row with no score."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            watchlist=[
                {"id": "w1", "mediaType": "movie", "mediaId": "m1", "movieId": "m1"},
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], Status.PLANNING.value)
        self.assertEqual(rows[0]["score"], "")

    def test_movie_rating_only(self):
        """A rating-only movie produces a Planning row with score and notes."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            ratings=[
                {
                    "id": "r1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "score": 9,
                    "review": "Great movie",
                    "ratedAt": "2026-01-05T00:00:00.000Z",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], Status.PLANNING.value)
        self.assertEqual(row["score"], 9)
        self.assertEqual(row["notes"], "Great movie")
        self.assertEqual(row["progressed_at"], "2026-01-05T00:00:00.000Z")

    def test_movie_not_referenced_produces_no_rows(self):
        """A movie with no watch history, watchlist, or rating produces nothing."""
        data = _export(movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}])

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(warnings, [])

    def test_movie_referenced_but_missing_from_export_warns(self):
        """A movie id referenced but absent from the export warns and is skipped."""
        data = _export(
            watchlist=[
                {
                    "id": "w1",
                    "mediaType": "movie",
                    "mediaId": "missing",
                    "movieId": "missing",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("missing", warnings[0])

    def test_movie_missing_tmdb_id_warns_and_is_skipped(self):
        """A movie record missing tmdbId warns and produces no row, not a crash."""
        data = _export(
            movies=[{"id": "m1", "title": "The Matrix"}],
            watchlist=[
                {"id": "w1", "mediaType": "movie", "mediaId": "m1", "movieId": "m1"},
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("m1", warnings[0])
        self.assertIn("tmdbId", warnings[0])

    def test_movie_watch_event_missing_watched_at_is_skipped(self):
        """A watch event missing watchedAt is dropped without crashing the rest."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "source": "plex",
                },
                {
                    "id": "wh2",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["end_date"], "2026-01-01T20:00:00.000Z")
        self.assertEqual(len(warnings), 1)
        self.assertIn("watchedAt", warnings[0])

    def test_movie_rating_missing_score_is_skipped_without_crash(self):
        """A rating missing score does not apply score/notes, and doesn't crash."""
        data = _export(
            movies=[{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            ratings=[
                {
                    "id": "r1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "review": "Great movie",
                    "ratedAt": "2026-01-05T00:00:00.000Z",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], Status.PLANNING.value)
        self.assertEqual(row["score"], "")
        self.assertEqual(row["notes"], "")
        self.assertEqual(row["progressed_at"], "")
        self.assertEqual(len(warnings), 1)
        self.assertIn("score", warnings[0])


class EpisodeConversionTests(SimpleTestCase):
    """Tests for episode row generation in convert_marquee_export."""

    def _show_and_episode(self):
        shows = [{"id": "s1", "tvdbId": 12345, "title": "Severance"}]
        episodes = [
            {
                "id": "e1",
                "showId": "s1",
                "tvdbId": 999,
                "season": 1,
                "episodeNumber": 1,
            },
        ]
        return shows, episodes

    @patch("integrations.imports.marquee.tmdb.find")
    def test_episode_watched_once(self, mock_find):
        """A single episode watch event produces one episode row."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        shows, episodes = self._show_and_episode()
        data = _export(
            shows=shows,
            episodes=episodes,
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        episode_rows = [r for r in rows if r["media_type"] == MediaTypes.EPISODE.value]
        self.assertEqual(warnings, [])
        self.assertEqual(len(episode_rows), 1)
        row = episode_rows[0]
        self.assertEqual(row["media_id"], 95396)
        self.assertEqual(row["source"], Sources.TMDB.value)
        self.assertEqual(row["season_number"], 1)
        self.assertEqual(row["episode_number"], 1)
        self.assertEqual(row["end_date"], "2026-01-01T20:00:00.000Z")
        mock_find.assert_called_once_with("12345", "tvdb_id")

    @patch("integrations.imports.marquee.tmdb.find")
    def test_episode_watched_twice_produces_two_rows(self, mock_find):
        """Two episode watch events produce two episode rows."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        shows, episodes = self._show_and_episode()
        data = _export(
            shows=shows,
            episodes=episodes,
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
                {
                    "id": "wh2",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-03-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, _warnings = convert_marquee_export(data)

        episode_rows = [r for r in rows if r["media_type"] == MediaTypes.EPISODE.value]
        self.assertEqual(len(episode_rows), 2)
        mock_find.assert_called_once()

    @patch("integrations.imports.marquee.tmdb.find")
    def test_unresolvable_show_skips_with_warning(self, mock_find):
        """A show with no matching TMDB id warns and produces no rows."""
        mock_find.return_value = {"tv_results": []}
        shows, episodes = self._show_and_episode()
        data = _export(
            shows=shows,
            episodes=episodes,
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("Severance", warnings[0])

    @patch("integrations.imports.marquee.tmdb.find")
    def test_tmdb_find_error_skips_with_warning(self, mock_find):
        """A TMDB lookup failure warns and produces no rows."""
        mock_find.side_effect = ProviderAPIError(Sources.TMDB.value, Exception("boom"))
        shows, episodes = self._show_and_episode()
        data = _export(
            shows=shows,
            episodes=episodes,
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(len(warnings), 1)

    @patch("integrations.imports.marquee.tmdb.find")
    def test_episode_watch_event_missing_watched_at_is_skipped(self, mock_find):
        """An episode watch event missing watchedAt is dropped, not a crash."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        shows, episodes = self._show_and_episode()
        data = _export(
            shows=shows,
            episodes=episodes,
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "source": "plex",
                },
                {
                    "id": "wh2",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        episode_rows = [r for r in rows if r["media_type"] == MediaTypes.EPISODE.value]
        self.assertEqual(len(episode_rows), 1)
        self.assertEqual(episode_rows[0]["end_date"], "2026-01-01T20:00:00.000Z")
        self.assertEqual(len(warnings), 1)
        self.assertIn("watchedAt", warnings[0])


def _season_metadata(max_progress):
    return {"max_progress": max_progress, "episodes": []}


class TvSeasonRollupTests(SimpleTestCase):
    """Tests for TV/Season completion rollup rows."""

    def _base_data(
        self,
        episode_numbers_watched,
        watched_at="2026-01-01T20:00:00.000Z",
    ):
        shows = [{"id": "s1", "tvdbId": 12345, "title": "Severance"}]
        episodes = [
            {
                "id": f"e{n}",
                "showId": "s1",
                "tvdbId": 900 + n,
                "season": 1,
                "episodeNumber": n,
            }
            for n in episode_numbers_watched
        ]
        history = [
            {
                "id": f"wh{n}",
                "mediaType": "episode",
                "mediaId": f"e{n}",
                "episodeId": f"e{n}",
                "watchedAt": watched_at,
                "source": "plex",
            }
            for n in episode_numbers_watched
        ]
        return _export(shows=shows, episodes=episodes, watchHistory=history)

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_season_completed_marks_season_and_show(self, mock_metadata, mock_find):
        """Watching every episode marks both the season and show Completed."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}

        def metadata_side_effect(media_type, *args, **kwargs):  # noqa: ARG001
            if media_type == MediaTypes.TV.value:
                return {"last_episode_season": 1}
            return _season_metadata(max_progress=2)

        mock_metadata.side_effect = metadata_side_effect

        data = self._base_data([1, 2])
        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        season_row = next(r for r in rows if r["media_type"] == MediaTypes.SEASON.value)
        tv_row = next(r for r in rows if r["media_type"] == MediaTypes.TV.value)
        self.assertEqual(season_row["status"], Status.COMPLETED.value)
        self.assertEqual(tv_row["status"], Status.COMPLETED.value)

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_season_in_progress_when_episodes_remain(self, mock_metadata, mock_find):
        """Watching only some episodes marks the season and show In progress."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}

        def metadata_side_effect(media_type, *args, **kwargs):  # noqa: ARG001
            if media_type == MediaTypes.TV.value:
                return {"last_episode_season": 1}
            return _season_metadata(max_progress=10)

        mock_metadata.side_effect = metadata_side_effect

        data = self._base_data([1])
        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        season_row = next(r for r in rows if r["media_type"] == MediaTypes.SEASON.value)
        tv_row = next(r for r in rows if r["media_type"] == MediaTypes.TV.value)
        self.assertEqual(season_row["status"], Status.IN_PROGRESS.value)
        self.assertEqual(tv_row["status"], Status.IN_PROGRESS.value)

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_show_score_and_notes_from_rating(self, mock_metadata, mock_find):
        """A show rating populates the TV row's score and notes."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        mock_metadata.side_effect = lambda media_type, *a, **k: (  # noqa: ARG005
            {"last_episode_season": 1}
            if media_type == MediaTypes.TV.value
            else _season_metadata(max_progress=1)
        )

        data = self._base_data([1])
        data["ratings"] = [
            {
                "id": "r1",
                "mediaType": "show",
                "mediaId": "s1",
                "showId": "s1",
                "score": 8,
                "review": "Loved it",
                "ratedAt": "2026-01-02T00:00:00.000Z",
            },
        ]
        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        tv_row = next(r for r in rows if r["media_type"] == MediaTypes.TV.value)
        self.assertEqual(tv_row["score"], 8)
        self.assertEqual(tv_row["notes"], "Loved it")

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_tv_and_season_rows_precede_episode_rows(self, mock_metadata, mock_find):
        """Bulk import requires tv, then season, then episode rows.

        See the plan's Global Constraints note on row order.
        """
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        mock_metadata.side_effect = lambda media_type, *a, **k: (  # noqa: ARG005
            {"last_episode_season": 1}
            if media_type == MediaTypes.TV.value
            else _season_metadata(max_progress=1)
        )

        data = self._base_data([1])
        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        media_type_order = [r["media_type"] for r in rows]
        tv_index = media_type_order.index(MediaTypes.TV.value)
        season_index = media_type_order.index(MediaTypes.SEASON.value)
        episode_index = media_type_order.index(MediaTypes.EPISODE.value)
        self.assertLess(tv_index, season_index)
        self.assertLess(season_index, episode_index)

    def _two_season_data(self):
        """Build a show with one watched episode each in season 1 and season 2."""
        shows = [{"id": "s1", "tvdbId": 12345, "title": "Severance"}]
        episodes = [
            {
                "id": "e1",
                "showId": "s1",
                "tvdbId": 901,
                "season": 1,
                "episodeNumber": 1,
            },
            {
                "id": "e2",
                "showId": "s1",
                "tvdbId": 902,
                "season": 2,
                "episodeNumber": 1,
            },
        ]
        history = [
            {
                "id": "wh1",
                "mediaType": "episode",
                "mediaId": "e1",
                "episodeId": "e1",
                "watchedAt": "2026-01-01T20:00:00.000Z",
                "source": "plex",
            },
            {
                "id": "wh2",
                "mediaType": "episode",
                "mediaId": "e2",
                "episodeId": "e2",
                "watchedAt": "2026-02-01T20:00:00.000Z",
                "source": "plex",
            },
        ]
        return _export(shows=shows, episodes=episodes, watchHistory=history)

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_season_tmdb_failure_drops_only_that_seasons_episodes(
        self,
        mock_metadata,
        mock_find,
    ):
        """A season-level TMDB failure drops only that season's episode rows.

        The show-level TV metadata call succeeds, season 1's metadata call
        fails, and season 2's metadata call succeeds. Season 1's episode
        rows must not be orphaned in the output (Finding 1).
        """
        mock_find.return_value = {"tv_results": [{"id": 95396}]}

        def metadata_side_effect(media_type, *args, **kwargs):  # noqa: ARG001
            if media_type == MediaTypes.TV.value:
                return {"last_episode_season": 2}
            season_number = kwargs.get("season_numbers", [None])[0]
            if season_number == 1:
                raise ProviderAPIError(Sources.TMDB.value, Exception("boom"))
            return _season_metadata(max_progress=1)

        mock_metadata.side_effect = metadata_side_effect

        data = self._two_season_data()
        rows, warnings = convert_marquee_export(data)

        episode_rows = [r for r in rows if r["media_type"] == MediaTypes.EPISODE.value]
        season_rows = [r for r in rows if r["media_type"] == MediaTypes.SEASON.value]
        episode_season_numbers = {r["season_number"] for r in episode_rows}

        # No episode rows for season 1 (its season row failed to resolve).
        self.assertNotIn(1, episode_season_numbers)
        # Episode rows for season 2 do appear.
        expected_season = 2
        self.assertIn(expected_season, episode_season_numbers)
        # Only one season row was produced (for season 2).
        self.assertEqual(len(season_rows), 1)
        self.assertEqual(season_rows[0]["season_number"], expected_season)
        # Exactly one warning for the failed season lookup.
        self.assertEqual(len(warnings), 1)
        self.assertIn("S1", warnings[0])

        # Row ordering invariant still holds: tv, season, episode.
        media_type_order = [r["media_type"] for r in rows]
        tv_index = media_type_order.index(MediaTypes.TV.value)
        season_index = media_type_order.index(MediaTypes.SEASON.value)
        episode_index = media_type_order.index(MediaTypes.EPISODE.value)
        self.assertLess(tv_index, season_index)
        self.assertLess(season_index, episode_index)

    @patch("integrations.imports.marquee.tmdb.find")
    @patch("integrations.imports.marquee.services.get_media_metadata")
    def test_show_tmdb_failure_produces_zero_rows_for_that_show(
        self,
        mock_metadata,
        mock_find,
    ):
        """A show-level TMDB failure produces zero rows of any media_type.

        Without this, the show's episode rows (already built in
        _build_episode_rows) would survive even though the show never got
        a TV row or any Season rows (Finding 1).
        """
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        mock_metadata.side_effect = ProviderAPIError(
            Sources.TMDB.value,
            Exception("boom"),
        )

        data = self._two_season_data()
        rows, warnings = convert_marquee_export(data)

        self.assertEqual(rows, [])
        self.assertEqual(len(warnings), 1)


class ShowPlanningRowTests(SimpleTestCase):
    """Tests for watchlist-only / rating-only show rows."""

    @patch("integrations.imports.marquee.tmdb.find")
    def test_show_watchlist_only_produces_planning_row(self, mock_find):
        """A watchlist-only show produces a Planning row."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        data = _export(
            shows=[{"id": "s1", "tvdbId": 12345, "title": "Severance"}],
            watchlist=[
                {"id": "w1", "mediaType": "show", "mediaId": "s1", "showId": "s1"},
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["media_type"], MediaTypes.TV.value)
        self.assertEqual(rows[0]["status"], Status.PLANNING.value)

    @patch("integrations.imports.marquee.tmdb.find")
    def test_show_rating_only_produces_planning_row_with_score(self, mock_find):
        """A rating-only show produces a Planning row with the rating's score."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        data = _export(
            shows=[{"id": "s1", "tvdbId": 12345, "title": "Severance"}],
            ratings=[
                {
                    "id": "r1",
                    "mediaType": "show",
                    "mediaId": "s1",
                    "showId": "s1",
                    "score": 7,
                    "review": "",
                    "ratedAt": "2026-01-02T00:00:00.000Z",
                },
            ],
        )

        rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], Status.PLANNING.value)
        self.assertEqual(rows[0]["score"], 7)

    @patch("integrations.imports.marquee.tmdb.find")
    def test_show_with_watched_episodes_not_duplicated_in_planning_rows(
        self,
        mock_find,
    ):
        """A show with watch history must get exactly one TV row, not two."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        data = _export(
            shows=[{"id": "s1", "tvdbId": 12345, "title": "Severance"}],
            episodes=[
                {
                    "id": "e1",
                    "showId": "s1",
                    "tvdbId": 901,
                    "season": 1,
                    "episodeNumber": 1,
                },
            ],
            watchHistory=[
                {
                    "id": "wh1",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
            watchlist=[
                {"id": "w1", "mediaType": "show", "mediaId": "s1", "showId": "s1"},
            ],
        )

        with patch(
            "integrations.imports.marquee.services.get_media_metadata",
        ) as mock_metadata:
            mock_metadata.side_effect = lambda media_type, *a, **k: (  # noqa: ARG005
                {"last_episode_season": 1}
                if media_type == MediaTypes.TV.value
                else _season_metadata(max_progress=1)
            )
            rows, warnings = convert_marquee_export(data)

        self.assertEqual(warnings, [])
        tv_rows = [r for r in rows if r["media_type"] == MediaTypes.TV.value]
        self.assertEqual(len(tv_rows), 1)
