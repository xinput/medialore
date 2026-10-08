from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils.dateparse import parse_datetime

from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from integrations.imports import (
    helpers,
)
from integrations.imports.trakt import TraktImporter, get_access_token, importer

mock_path = Path(__file__).resolve().parent.parent / "mock_data"
app_mock_path = (
    Path(__file__).resolve().parent.parent.parent.parent / "app" / "tests" / "mock_data"
)


class ImportTrakt(TestCase):
    """Test importing media from Trakt."""

    def setUp(self):
        """Create user for the tests."""
        credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)

    @patch("integrations.imports.trakt.TraktImporter._is_anime_movie")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_movie(self, mock_get_metadata, mock_is_anime_movie):
        """Test processing a movie entry."""
        movie_entry = {
            "type": "movie",
            "movie": {"title": "Test Movie", "ids": {"tmdb": 67890}},
            "watched_at": "2023-01-02T00:00:00.000Z",
        }

        mock_get_metadata.return_value = {
            "title": "Test Movie",
            "image": "movie_image.jpg",
        }
        mock_is_anime_movie.return_value = False

        trakt_importer = TraktImporter("test", self.user, "new")
        trakt_importer.process_watched_movie(movie_entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 1)
        self.assertEqual(len(trakt_importer.media_instances[MediaTypes.MOVIE.value]), 1)

        # Verify progress is set to 1 for completed movies
        movie_obj = trakt_importer.bulk_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(movie_obj.progress, 1)

        # progressed_at (the live field "Last watched" reads) must match the
        # real watched_at date, not fall back to MonitorField's own default
        # of "now" at construction time.
        self.assertEqual(
            movie_obj.progressed_at,
            parse_datetime("2023-01-02T00:00:00.000Z"),
        )

        # Re-processing the exact same entry (same watched_at) is the same watch
        # event re-imported, not a new repeat - it must not be added again.
        trakt_importer.process_watched_movie(movie_entry)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 1)

    def test_process_watched_movie_adds_genuine_repeat(self):
        """Test a movie watched at a different time is added as a new repeat."""
        with (
            patch(
                "integrations.imports.trakt.TraktImporter._get_metadata",
            ) as mock_get_metadata,
            patch(
                "integrations.imports.trakt.TraktImporter._is_anime_movie",
                return_value=False,
            ),
        ):
            mock_get_metadata.return_value = {
                "title": "Test Movie",
                "image": "movie_image.jpg",
            }
            trakt_importer = TraktImporter("test", self.user, "new")
            trakt_importer.process_watched_movie(
                {
                    "type": "movie",
                    "movie": {"title": "Test Movie", "ids": {"tmdb": 67890}},
                    "watched_at": "2023-01-02T00:00:00.000Z",
                },
            )
            trakt_importer.process_watched_movie(
                {
                    "type": "movie",
                    "movie": {"title": "Test Movie", "ids": {"tmdb": 67890}},
                    "watched_at": "2024-06-01T00:00:00.000Z",
                },
            )

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 2)

    def test_process_watched_movie_skips_already_imported_instance(self):
        """Test a movie already in the database isn't re-added on a second run."""
        movie_item = Item.objects.create(
            media_id="67890",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="movie_image.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            end_date=parse_datetime("2023-01-02T00:00:00.000Z"),
            status=Status.COMPLETED.value,
            progress=1,
        )

        movie_entry = {
            "type": "movie",
            "movie": {"title": "Test Movie", "ids": {"tmdb": 67890}},
            "watched_at": "2023-01-02T00:00:00.000Z",
        }

        with (
            patch("integrations.imports.trakt.TraktImporter._get_metadata"),
            patch(
                "integrations.imports.trakt.TraktImporter._is_anime_movie",
                return_value=False,
            ),
        ):
            trakt_importer = TraktImporter("test", self.user, "new")
            trakt_importer.process_watched_movie(movie_entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 0)

    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_episode(self, mock_get_metadata):
        """Test processing an episode entry."""
        episode_entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 1, "title": "Pilot"},
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 1,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [{"episode_number": 1, "still_path": "/still.jpg"}],
                    "max_progress": 1,
                }
            return None

        mock_get_metadata.side_effect = mock_metadata_side_effect

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_watched_episode(episode_entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.SEASON.value]), 1)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.EPISODE.value]), 1)

        # Re-processing the exact same entry (same watched_at) is the same watch
        # event re-imported, not a new repeat - it must not be added again.
        trakt_importer.process_watched_episode(episode_entry)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.EPISODE.value]), 1)

    def test_process_watched_episode_adds_to_existing_show(self):
        """Test a new episode is added to a show that already exists in the DB."""
        tv_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={
                "title": "Test Show",
                "image": "tv_image.jpg",
            },
        )
        tv_obj = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={
                "title": "Season 1",
                "image": "season_image.jpg",
            },
        )
        Season.objects.get_or_create(
            item=season_item,
            user=self.user,
            related_tv=tv_obj,
            defaults={
                "status": Status.IN_PROGRESS.value,
            },
        )

        episode_entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 2, "title": "Episode 2"},
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "watched_at": "2023-02-01T00:00:00.000Z",
        }

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 2,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [
                        {"episode_number": 1, "still_path": "/still1.jpg"},
                        {"episode_number": 2, "still_path": "/still2.jpg"},
                    ],
                    "max_progress": 2,
                }
            return None

        with patch(
            "integrations.imports.trakt.TraktImporter._get_metadata",
            side_effect=mock_metadata_side_effect,
        ):
            trakt_importer = TraktImporter("testuser", self.user, "new")
            trakt_importer.process_watched_episode(episode_entry)

        # The existing TV/Season rows must be reused, not duplicated
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 0)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.SEASON.value]), 0)
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.EPISODE.value]), 1)
        episode_obj = trakt_importer.bulk_media[MediaTypes.EPISODE.value][0]
        self.assertEqual(
            episode_obj.related_season,
            trakt_importer.media_instances[MediaTypes.SEASON.value]["12345:1"][0],
        )

    def test_process_watched_episode_completes_existing_reused_season(self):
        """Test completing a reused season/show queues a status update for it.

        season_obj/tv_obj are mutated in place by _update_completion_status,
        but they're rows that already existed in the database before this
        run (reused via _get_or_create_head_object) - bulk_create_media will
        never write them, so the completion flip must be explicitly queued
        for bulk_update_media or it's silently lost.
        """
        tv_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={
                "title": "Test Show",
                "image": "tv_image.jpg",
            },
        )
        tv_obj = TV.objects.create(
            item=tv_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={
                "title": "Season 1",
                "image": "season_image.jpg",
            },
        )
        season_obj, _ = Season.objects.get_or_create(
            item=season_item,
            user=self.user,
            related_tv=tv_obj,
            defaults={
                "status": Status.IN_PROGRESS.value,
            },
        )
        episode1_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            defaults={
                "title": "Episode 1",
                "image": "still1.jpg",
            },
        )
        # save_base bypasses Episode.save()'s own completion side effects
        # (which would hit the real, unmocked app-level metadata provider) -
        # this test only needs the row to exist for the reconciliation count.
        Episode.save_base(
            Episode(
                item=episode1_item,
                related_season=season_obj,
                end_date=parse_datetime("2023-01-01T00:00:00.000Z"),
            ),
        )

        # The show's only missing episode is the season (and series) finale
        episode_entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 2, "title": "Finale"},
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "watched_at": "2023-02-01T00:00:00.000Z",
        }

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 2,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [
                        {"episode_number": 1, "still_path": "/still1.jpg"},
                        {"episode_number": 2, "still_path": "/still2.jpg"},
                    ],
                    "max_progress": 2,
                }
            return None

        with patch(
            "integrations.imports.trakt.TraktImporter._get_metadata",
            side_effect=mock_metadata_side_effect,
        ):
            trakt_importer = TraktImporter("testuser", self.user, "new")
            trakt_importer.process_watched_episode(episode_entry)

        reused_season = trakt_importer.media_instances[MediaTypes.SEASON.value][
            "12345:1"
        ][0]
        reused_tv = trakt_importer.media_instances[MediaTypes.TV.value]["12345"][0]
        # these are the rows already in the DB, not fresh builds
        self.assertEqual(reused_season.pk, season_obj.pk)
        self.assertEqual(reused_tv.pk, tv_obj.pk)
        self.assertEqual(reused_season.status, Status.COMPLETED.value)
        self.assertEqual(reused_tv.status, Status.COMPLETED.value)
        self.assertIn(
            reused_season, trakt_importer.bulk_update_media[MediaTypes.SEASON.value]
        )
        self.assertIn(reused_tv, trakt_importer.bulk_update_media[MediaTypes.TV.value])
        self.assertIn(
            "status", trakt_importer.update_fields_by_type[MediaTypes.SEASON.value]
        )
        self.assertIn(
            "status", trakt_importer.update_fields_by_type[MediaTypes.TV.value]
        )

    def test_process_watched_episode_completes_season_out_of_order(self):
        """Test a season completes even when history isn't broadcast order.

        Completes when its finale isn't the last entry processed in the
        import run - Trakt history isn't guaranteed to be in broadcast
        order, so completion must depend on total coverage, not on which
        entry happens to carry the finale's episode_number.
        """
        episode_entries = [
            {
                "type": "episode",
                "episode": {"season": 1, "number": number, "title": f"Ep {number}"},
                "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
                "watched_at": f"2023-01-0{order}T00:00:00.000Z",
            }
            # Finale (episode 3) is watched/imported first, not last.
            for order, number in enumerate([3, 1, 2], start=1)
        ]

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 3,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [
                        {"episode_number": 1, "still_path": "/still1.jpg"},
                        {"episode_number": 2, "still_path": "/still2.jpg"},
                        {"episode_number": 3, "still_path": "/still3.jpg"},
                    ],
                    "max_progress": 3,
                }
            return None

        with patch(
            "integrations.imports.trakt.TraktImporter._get_metadata",
            side_effect=mock_metadata_side_effect,
        ):
            trakt_importer = TraktImporter("testuser", self.user, "new")
            for entry in episode_entries:
                trakt_importer.process_watched_episode(entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.EPISODE.value]), 3)
        season_obj = trakt_importer.media_instances[MediaTypes.SEASON.value]["12345:1"][
            0
        ]
        tv_obj = trakt_importer.media_instances[MediaTypes.TV.value]["12345"][0]
        self.assertEqual(season_obj.status, Status.COMPLETED.value)
        self.assertEqual(tv_obj.status, Status.COMPLETED.value)

    def test_process_watched_episode_overwrite_mode_still_recreates(self):
        """Test overwrite mode builds fresh head objects regardless of DB rows."""
        tv_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={
                "title": "Test Show",
                "image": "tv_image.jpg",
            },
        )
        TV.objects.create(item=tv_item, user=self.user, status=Status.IN_PROGRESS.value)

        episode_entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 1, "title": "Pilot"},
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 1,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [{"episode_number": 1, "still_path": "/still.jpg"}],
                    "max_progress": 1,
                }
            return None

        with patch(
            "integrations.imports.trakt.TraktImporter._get_metadata",
            side_effect=mock_metadata_side_effect,
        ):
            trakt_importer = TraktImporter("testuser", self.user, "overwrite")
            trakt_importer.process_watched_episode(episode_entry)

        # overwrite mode always builds a fresh TV row, even though one exists -
        # the existing row is deleted later by cleanup_existing_media
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertIn(
            "12345",
            trakt_importer.to_delete[MediaTypes.TV.value][Sources.TMDB.value],
        )

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watchlist(self, mock_get_metadata, mock_make_request):
        """Test processing a watchlist entry."""
        watchlist_entry = {
            "listed_at": "2023-01-01T00:00:00.000Z",
            "type": "show",
            "show": {"title": "Watchlist Show", "ids": {"tmdb": 54321}},
        }

        mock_make_request.return_value = [watchlist_entry]
        mock_get_metadata.return_value = {
            "title": "Watchlist Show",
            "image": "show_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_watchlist()

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 1)
        tv_obj = trakt_importer.bulk_media[MediaTypes.TV.value][0]
        self.assertEqual(tv_obj.status, Status.PLANNING.value)

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_ratings(self, mock_get_metadata, mock_make_request):
        """Test processing a rating entry."""
        rating_entry = {
            "rated_at": "2023-01-01T00:00:00.000Z",
            "type": "movie",
            "movie": {"title": "Rated Movie", "ids": {"tmdb": 238}},
            "rating": 8,
        }

        mock_make_request.return_value = [rating_entry]
        mock_get_metadata.return_value = {
            "title": "Rated Movie",
            "image": "movie_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_ratings()

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 1)
        movie_obj = trakt_importer.bulk_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(movie_obj.score, 8)

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_comments(self, mock_get_metadata, mock_make_request):
        """Test processing paginated comments from Trakt."""
        # First page with one comment
        first_page = [
            {
                "type": "movie",
                "movie": {"title": "Commented Movie", "ids": {"tmdb": 123}},
                "comment": {
                    "comment": "Great movie!",
                    "updated_at": "2023-01-01T00:00:00.000Z",
                },
            },
        ]

        # Second empty page to stop pagination
        second_page = []

        mock_make_request.side_effect = [first_page, second_page]
        mock_get_metadata.return_value = {
            "title": "Commented Movie",
            "image": "movie_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_comments()

        calls = mock_make_request.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertIn("?page=1&limit=1000", calls[0].args[0])  # First page
        self.assertIn("?page=2&limit=1000", calls[1].args[0])  # Second page

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 1)
        movie_obj = trakt_importer.bulk_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(movie_obj.notes, "Great movie!")

    @patch("integrations.imports.trakt.TraktImporter._is_anime_movie")
    @patch("integrations.imports.trakt.TraktImporter._get_paginated_data")
    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_public_import_full_flow(
        self,
        mock_get_metadata,
        mock_make_request,
        mock_get_paginated,
        mock_is_anime_movie,
    ):
        """Test full import flow with public username (no OAuth)."""
        mock_get_paginated.side_effect = [
            [
                {
                    "type": "movie",
                    "movie": {"title": "Public Movie", "ids": {"tmdb": 999}},
                    "watched_at": "2023-01-01T00:00:00.000Z",
                },
            ],
            [],  # Empty comments
        ]

        mock_make_request.return_value = []

        mock_get_metadata.return_value = {
            "title": "Public Movie",
            "image": "movie.jpg",
        }
        mock_is_anime_movie.return_value = False

        imported_counts, _ = importer(None, self.user, "new", "public_user")

        self.assertEqual(imported_counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    @patch("integrations.imports.trakt.TraktImporter._is_anime_movie")
    @patch("integrations.imports.trakt.TraktImporter._get_paginated_data")
    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_oauth_import_full_flow(
        self,
        mock_get_metadata,
        mock_make_request,
        mock_get_paginated,
        mock_is_anime_movie,
    ):
        """Test full import flow with OAuth token."""
        mock_get_paginated.side_effect = [
            [
                {
                    "type": "movie",
                    "movie": {"title": "OAuth Movie", "ids": {"tmdb": 888}},
                    "watched_at": "2023-01-01T00:00:00.000Z",
                },
            ],
            [],  # Empty comments
        ]

        mock_make_request.return_value = []

        mock_get_metadata.return_value = {
            "title": "OAuth Movie",
            "image": "movie.jpg",
        }
        mock_is_anime_movie.return_value = False

        encrypted_token = helpers.encrypt("test_refresh_token")
        imported_counts, _ = importer(
            encrypted_token,
            self.user,
            "new",
            "oauth_user",
        )

        self.assertEqual(imported_counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_trakt_importer_with_refresh_token(self):
        """Test TraktImporter initialization with refresh token."""
        encrypted_token = helpers.encrypt("test_token")
        importer = TraktImporter(
            "testuser",
            self.user,
            "new",
            refresh_token=encrypted_token,
        )

        self.assertEqual(importer.username, "testuser")
        self.assertEqual(importer.refresh_token, encrypted_token)
        self.assertEqual(importer.mode, "new")

    def test_trakt_importer_without_refresh_token(self):
        """Test TraktImporter initialization without refresh token (public)."""
        importer = TraktImporter("testuser", self.user, "new", refresh_token=None)

        self.assertEqual(importer.username, "testuser")
        self.assertIsNone(importer.refresh_token)
        self.assertEqual(importer.mode, "new")

    @patch("integrations.imports.trakt.update_refresh_token")
    @patch("app.providers.services.api_request")
    def test_get_access_token_uses_redirect_uri(self, mock_api_request, _):
        """Test refreshing Trakt tokens sends the configured redirect URI."""
        mock_api_request.return_value = {
            "access_token": "access-token",
            "refresh_token": "new-refresh-token",
        }
        encrypted_token = helpers.encrypt("refresh-token")

        access_token = get_access_token(
            encrypted_token,
            redirect_uri="https://almanac.example.com/import/trakt/private",
        )

        self.assertEqual(access_token, "access-token")
        params = mock_api_request.call_args.kwargs["params"]
        self.assertEqual(
            params["redirect_uri"],
            "https://almanac.example.com/import/trakt/private",
        )

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_ratings_overwrites_existing_score(
        self,
        mock_get_metadata,
        mock_make_request,
    ):
        """Test re-rating an already-tracked movie overwrites its score."""
        movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Rated Movie",
            image="movie_image.jpg",
        )
        existing_movie = Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            score=5,
        )

        rating_entry = {
            "rated_at": "2023-01-01T00:00:00.000Z",
            "type": "movie",
            "movie": {"title": "Rated Movie", "ids": {"tmdb": 238}},
            "rating": 9,
        }

        mock_make_request.return_value = [rating_entry]
        mock_get_metadata.return_value = {
            "title": "Rated Movie",
            "image": "movie_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_ratings()

        # No new Movie row created - the existing one is queued for update
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 0)
        self.assertEqual(
            len(trakt_importer.bulk_update_media[MediaTypes.MOVIE.value]), 1
        )
        updated_movie = trakt_importer.bulk_update_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(updated_movie.pk, existing_movie.pk)
        self.assertEqual(updated_movie.score, 9)
        # status/progress on the existing row must be untouched by a rating entry
        self.assertEqual(updated_movie.status, Status.COMPLETED.value)
        self.assertEqual(updated_movie.progress, 1)

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_ratings_does_not_complete_partially_watched_movie(
        self,
        mock_get_metadata,
        mock_make_request,
    ):
        """Rating a partially-watched movie must not force progress/status.

        _process_generic_entry injects progress=1 into attribute_updates for
        movie ratings/comments (since movies default to Status.COMPLETED when
        no explicit status is given). Per Decision 4, that injected progress
        must never be written to an existing, already-persisted row - only
        score/notes may be overwritten on it.
        """
        movie_item = Item.objects.create(
            media_id="555",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Partially Watched Movie",
            image="movie_image.jpg",
        )
        # Movies have a binary max_progress of 1 - Media.save()'s
        # process_progress auto-completes a movie the instant progress
        # reaches max_progress, so "partially watched, not completed" for a
        # movie means started (in progress) but progress still at 0.
        existing_movie = Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
            score=None,
        )

        rating_entry = {
            "rated_at": "2023-01-01T00:00:00.000Z",
            "type": "movie",
            "movie": {"title": "Partially Watched Movie", "ids": {"tmdb": 555}},
            "rating": 7,
        }

        mock_make_request.return_value = [rating_entry]
        mock_get_metadata.return_value = {
            "title": "Partially Watched Movie",
            "image": "movie_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_ratings()

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 0)
        self.assertEqual(
            len(trakt_importer.bulk_update_media[MediaTypes.MOVIE.value]), 1
        )
        updated_movie = trakt_importer.bulk_update_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(updated_movie.pk, existing_movie.pk)
        self.assertEqual(updated_movie.score, 7)
        # status/progress on the existing row must be untouched by a rating
        # entry, even though _process_generic_entry injects progress=1 for
        # movies whose attribute_updates has no explicit status.
        self.assertEqual(updated_movie.status, Status.IN_PROGRESS.value)
        self.assertEqual(updated_movie.progress, 0)
        self.assertNotIn(
            "progress",
            trakt_importer.update_fields_by_type[MediaTypes.MOVIE.value],
        )
        self.assertNotIn(
            "status",
            trakt_importer.update_fields_by_type[MediaTypes.MOVIE.value],
        )
        self.assertEqual(
            trakt_importer.update_fields_by_type[MediaTypes.MOVIE.value],
            ["score"],
        )

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_comments_overwrites_existing_notes(
        self,
        mock_get_metadata,
        mock_make_request,
    ):
        """Test re-commenting on an already-tracked movie overwrites its notes."""
        movie_item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Commented Movie",
            image="movie_image.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            notes="Old comment",
        )

        comment_entry = {
            "type": "movie",
            "movie": {"title": "Commented Movie", "ids": {"tmdb": 123}},
            "comment": {
                "comment": "Updated comment!",
                "updated_at": "2023-06-01T00:00:00.000Z",
            },
        }

        mock_make_request.side_effect = [[comment_entry], []]
        mock_get_metadata.return_value = {
            "title": "Commented Movie",
            "image": "movie_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_comments()

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 0)
        self.assertEqual(
            len(trakt_importer.bulk_update_media[MediaTypes.MOVIE.value]), 1
        )
        updated_movie = trakt_importer.bulk_update_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(updated_movie.notes, "Updated comment!")

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_ratings_after_episode_reconciliation_in_same_run(
        self,
        mock_get_metadata,
        mock_make_request,
    ):
        """Test a show reconciled via history and then rated in the same run.

        Both mutations land on the same cached object (update_fields_by_type
        is shared per media_type across the whole run, not per-object) - if
        they instead diverged onto two different Python instances for the
        same DB row, whichever queued update ran last in bulk_update_with_history
        would silently overwrite the other's field with its stale loaded value.
        """
        tv_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={
                "title": "Test Show",
                "image": "tv_image.jpg",
            },
        )
        tv_obj = TV.objects.create(
            item=tv_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={
                "title": "Season 1",
                "image": "season_image.jpg",
            },
        )
        Season.objects.get_or_create(
            item=season_item,
            user=self.user,
            related_tv=tv_obj,
            defaults={
                "status": Status.IN_PROGRESS.value,
            },
        )

        episode_entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 1, "title": "Finale"},
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "watched_at": "2023-02-01T00:00:00.000Z",
        }
        rating_entry = {
            "rated_at": "2023-02-02T00:00:00.000Z",
            "type": "show",
            "show": {"title": "Test Show", "ids": {"tmdb": 12345}},
            "rating": 9,
        }

        def mock_metadata_side_effect(media_type, _, __, ___=None, **__kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv_image.jpg",
                    "last_episode_season": 1,
                    "max_progress": 1,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season_image.jpg",
                    "episodes": [{"episode_number": 1, "still_path": "/still.jpg"}],
                    "max_progress": 1,
                }
            return None

        mock_get_metadata.side_effect = mock_metadata_side_effect
        mock_make_request.return_value = [rating_entry]

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_watched_episode(episode_entry)
        trakt_importer.process_ratings()

        self.assertEqual(len(trakt_importer.bulk_update_media[MediaTypes.TV.value]), 1)
        updated_tv = trakt_importer.bulk_update_media[MediaTypes.TV.value][0]
        self.assertEqual(updated_tv.pk, tv_obj.pk)
        self.assertEqual(updated_tv.status, Status.COMPLETED.value)
        self.assertEqual(updated_tv.score, 9)
        self.assertEqual(
            set(trakt_importer.update_fields_by_type[MediaTypes.TV.value]),
            {"status", "score"},
        )

    @patch("integrations.imports.trakt.TraktImporter._make_api_request")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watchlist_still_skips_existing_show(
        self,
        mock_get_metadata,
        mock_make_request,
    ):
        """Test a watchlist entry for an already-tracked show is still skipped."""
        tv_item = Item.objects.create(
            media_id="54321",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Watchlist Show",
            image="show_image.jpg",
        )
        TV.objects.create(item=tv_item, user=self.user, status=Status.IN_PROGRESS.value)

        watchlist_entry = {
            "listed_at": "2023-01-01T00:00:00.000Z",
            "type": "show",
            "show": {"title": "Watchlist Show", "ids": {"tmdb": 54321}},
        }

        mock_make_request.return_value = [watchlist_entry]
        mock_get_metadata.return_value = {
            "title": "Watchlist Show",
            "image": "show_image.jpg",
        }

        trakt_importer = TraktImporter("testuser", self.user, "new")
        trakt_importer.process_watchlist()

        # Must not downgrade the existing IN_PROGRESS show back to Planning
        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 0)
        self.assertEqual(len(trakt_importer.bulk_update_media[MediaTypes.TV.value]), 0)
