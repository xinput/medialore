from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import MediaTypes, Sources, Status
from integrations.imports.trakt import TraktImporter


def anime_metadata_side_effect(
    media_type,
    _media_id,
    _title,
    season_number=None,
    **_kw,
):
    """Fake anime metadata, shaped like the real provider responses."""
    if media_type == MediaTypes.ANIME_SERIES.value:
        return {"title": "My Hero Academia", "image": "series.jpg"}
    if media_type == MediaTypes.ANIME_SEASON.value:
        return {"title": "My Hero Academia", "image": "season1.jpg"}
    if media_type == "anime_series_with_seasons":
        return {
            "title": "My Hero Academia",
            "image": "series.jpg",
            "related": {"seasons": [{"season_number": 1}, {"season_number": 2}]},
            f"season/{season_number}": {
                "title": "My Hero Academia",
                "image": "season1.jpg",
                "max_progress": 2,
                "episodes": [
                    {"episode_number": 1, "image": "ep1.jpg"},
                    {"episode_number": 2, "image": "ep2.jpg"},
                ],
            },
        }
    return None


class ImportTraktAnime(TestCase):
    """Test that Trakt anime entries route to the TVDB-backed Anime models."""

    def setUp(self):
        """Create a user for the tests."""
        credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_episode_routes_anime_to_anime_models(
        self,
        mock_get_metadata,
        mock_is_anime,
    ):
        """A watched episode for a TVDB-mapped anime should create Anime* rows."""
        mock_is_anime.return_value = True
        mock_get_metadata.side_effect = anime_metadata_side_effect

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 1, "title": "Episode 1"},
            "show": {
                "title": "My Hero Academia",
                "ids": {"tmdb": 999, "tvdb": 305074},
            },
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer.process_watched_episode(entry)

        bulk_media = trakt_importer.bulk_media
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_SERIES.value]), 1)
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_SEASON.value]), 1)
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_EPISODE.value]), 1)
        self.assertNotIn(MediaTypes.TV.value, bulk_media)
        self.assertNotIn(MediaTypes.SEASON.value, bulk_media)
        self.assertNotIn(MediaTypes.EPISODE.value, bulk_media)

        anime_series = bulk_media[MediaTypes.ANIME_SERIES.value][0]
        self.assertEqual(anime_series.item.source, Sources.TVDB.value)
        self.assertEqual(anime_series.item.media_id, "305074")

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_episode_completes_anime_season_out_of_order(
        self,
        mock_get_metadata,
        mock_is_anime,
    ):
        """Test an anime season completes even when history isn't broadcast order.

        Completes when its finale isn't the last entry processed in the
        import run - Trakt history isn't guaranteed to be in broadcast
        order, so completion must depend on total coverage, not on which
        entry happens to carry the finale's episode_number.
        """
        mock_is_anime.return_value = True
        mock_get_metadata.side_effect = anime_metadata_side_effect

        trakt_importer = TraktImporter("test", self.user, "new")
        show = {"title": "My Hero Academia", "ids": {"tmdb": 999, "tvdb": 305074}}
        # Finale (episode 2) is watched/imported first, not last.
        for order, number in [(1, 2), (2, 1)]:
            trakt_importer.process_watched_episode(
                {
                    "type": "episode",
                    "episode": {"season": 1, "number": number, "title": f"Ep {number}"},
                    "show": show,
                    "watched_at": f"2023-01-0{order}T00:00:00.000Z",
                },
            )

        self.assertEqual(
            len(trakt_importer.bulk_media[MediaTypes.ANIME_EPISODE.value]),
            2,
        )
        season_obj = trakt_importer.media_instances[MediaTypes.ANIME_SEASON.value][
            "305074:1"
        ][0]
        self.assertEqual(season_obj.status, Status.COMPLETED.value)

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_episode_falls_back_to_tv_when_not_mapped(
        self,
        mock_get_metadata,
        mock_is_anime,
    ):
        """A TVDB id that isn't anime-mapped should fall through to the TV path."""
        mock_is_anime.return_value = False

        def tv_metadata_side_effect(media_type, *_args, **_kwargs):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Test Show",
                    "image": "tv.jpg",
                    "last_episode_season": 1,
                    "max_progress": 1,
                }
            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Season 1",
                    "image": "season.jpg",
                    "episodes": [{"episode_number": 1, "still_path": "/still.jpg"}],
                    "max_progress": 1,
                }
            return None

        mock_get_metadata.side_effect = tv_metadata_side_effect

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "episode",
            "episode": {"season": 1, "number": 1, "title": "Pilot"},
            "show": {
                "title": "Test Show",
                "ids": {"tmdb": 12345, "tvdb": 999},
            },
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer.process_watched_episode(entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertNotIn(MediaTypes.ANIME_SERIES.value, trakt_importer.bulk_media)
        self.assertNotIn(MediaTypes.ANIME_SEASON.value, trakt_importer.bulk_media)
        self.assertNotIn(MediaTypes.ANIME_EPISODE.value, trakt_importer.bulk_media)

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.tvdb_provider.series")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_generic_entry_routes_anime_show_watchlist(
        self,
        mock_get_metadata,
        mock_series,
        mock_is_anime,
    ):
        """A watchlisted anime show should create an AnimeSeries row, not TV."""
        mock_series.return_value = {
            "related": {"seasons": [{"season_number": 1}]},
        }
        mock_is_anime.return_value = True
        mock_get_metadata.side_effect = anime_metadata_side_effect

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "show",
            "show": {
                "title": "My Hero Academia",
                "ids": {"tmdb": 999, "tvdb": 305074},
            },
            "listed_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer._process_generic_entry(
            entry,
            "watchlist",
            {"status": "Planning"},
        )

        bulk_media = trakt_importer.bulk_media
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_SERIES.value]), 1)
        self.assertNotIn(MediaTypes.TV.value, bulk_media)

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_generic_entry_routes_anime_season_rating(
        self,
        mock_get_metadata,
        mock_is_anime,
    ):
        """A rated anime season should create AnimeSeason + parent AnimeSeries."""
        mock_is_anime.return_value = True
        mock_get_metadata.side_effect = anime_metadata_side_effect

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "season",
            "show": {
                "title": "My Hero Academia",
                "ids": {"tmdb": 999, "tvdb": 305074},
            },
            "season": {"number": 1},
            "rated_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer._process_generic_entry(entry, "rating", {"score": 9})

        bulk_media = trakt_importer.bulk_media
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_SEASON.value]), 1)
        self.assertEqual(len(bulk_media[MediaTypes.ANIME_SERIES.value]), 1)
        self.assertNotIn(MediaTypes.SEASON.value, bulk_media)
        self.assertNotIn(MediaTypes.TV.value, bulk_media)

    @patch("integrations.imports.trakt.anime_mappings.is_tvdb_anime_season")
    @patch("integrations.imports.trakt.tvdb_provider.series")
    def test_process_generic_entry_show_falls_back_to_tv_when_not_mapped(
        self,
        mock_series,
        mock_is_anime,
    ):
        """A TVDB-having show with no anime mapping should still go to TV."""
        mock_series.return_value = {"related": {"seasons": [{"season_number": 1}]}}
        mock_is_anime.return_value = False

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "show",
            "show": {
                "title": "Test Show",
                "ids": {"tmdb": 12345, "tvdb": 999},
            },
            "listed_at": "2023-01-01T00:00:00.000Z",
        }

        with patch(
            "integrations.imports.trakt.TraktImporter._get_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"title": "Test Show", "image": "tv.jpg"}
            trakt_importer._process_generic_entry(
                entry,
                "watchlist",
                {"status": "Planning"},
            )

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertNotIn(MediaTypes.ANIME_SERIES.value, trakt_importer.bulk_media)

    @patch("integrations.imports.trakt.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_movie_routes_anime_to_anime_model(
        self,
        mock_get_metadata,
        mock_get_mal_id,
    ):
        """A watched movie mapped to a MAL id should create an Anime row.

        Detection is MAL-based, but metadata still comes from TMDB - the
        importer must fetch metadata as a plain movie, not via MAL/Jikan.
        """
        mock_get_mal_id.return_value = (437, None)
        mock_get_metadata.return_value = {
            "title": "Perfect Blue",
            "image": "perfect_blue.jpg",
        }

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "movie",
            "movie": {"title": "Perfect Blue", "ids": {"tmdb": 10494}},
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer.process_watched_movie(entry)

        mock_get_metadata.assert_called_once_with(
            MediaTypes.MOVIE.value,
            "10494",
            "Perfect Blue",
        )

        bulk_media = trakt_importer.bulk_media
        self.assertEqual(len(bulk_media[MediaTypes.ANIME.value]), 1)
        self.assertNotIn(MediaTypes.MOVIE.value, bulk_media)

        anime_obj = bulk_media[MediaTypes.ANIME.value][0]
        self.assertEqual(anime_obj.item.source, Sources.TMDB.value)
        self.assertEqual(anime_obj.item.media_id, "10494")
        self.assertEqual(anime_obj.item.title, "Perfect Blue")
        self.assertEqual(anime_obj.progress, 1)
        self.assertEqual(anime_obj.status, Status.COMPLETED.value)

    @patch("integrations.imports.trakt.anime_mappings.get_mal_id_from_imdb")
    @patch("integrations.imports.trakt.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("integrations.imports.trakt.TraktImporter._get_metadata")
    def test_process_watched_movie_falls_back_to_movie_when_not_mapped(
        self,
        mock_get_metadata,
        mock_get_mal_id_tmdb,
        mock_get_mal_id_imdb,
    ):
        """A movie with no MAL mapping should still go to the plain Movie model."""
        mock_get_mal_id_tmdb.return_value = (None, None)
        mock_get_mal_id_imdb.return_value = (None, None)
        mock_get_metadata.return_value = {
            "title": "Test Movie",
            "image": "movie.jpg",
        }

        trakt_importer = TraktImporter("test", self.user, "new")
        entry = {
            "type": "movie",
            "movie": {
                "title": "Test Movie",
                "ids": {"tmdb": 67890, "imdb": "tt0000000"},
            },
            "watched_at": "2023-01-01T00:00:00.000Z",
        }

        trakt_importer.process_watched_movie(entry)

        self.assertEqual(len(trakt_importer.bulk_media[MediaTypes.MOVIE.value]), 1)
        self.assertNotIn(MediaTypes.ANIME.value, trakt_importer.bulk_media)
