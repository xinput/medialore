from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from django.test import TestCase

from app.models import MediaTypes, Sources
from app.providers import (
    igdb,
    mal,
    services,
    tmdb,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class ServicesTests(TestCase):
    """Test the services module functions."""

    @patch("app.providers.services.session.get")
    def test_api_request_get(self, mock_get):
        """Test the api_request function with GET method."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"data": "test"}
        mock_get.return_value = mock_response

        result = services.api_request(
            "TEST",
            "GET",
            "https://example.com/api",
            params={"param": "value"},
        )

        self.assertEqual(result, {"data": "test"})

        mock_get.assert_called_once()
        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs["url"], "https://example.com/api")
        self.assertEqual(kwargs["params"], {"param": "value"})
        self.assertIn("timeout", kwargs)

    @patch("app.providers.services.session.post")
    def test_api_request_post(self, mock_post):
        """Test the api_request function with POST method."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"data": "test"}
        mock_post.return_value = mock_response

        result = services.api_request(
            "TEST",
            "POST",
            "https://example.com/api",
            params={"json_param": "value"},
            data={"form_data": "value"},
        )

        self.assertEqual(result, {"data": "test"})

        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["url"], "https://example.com/api")
        self.assertEqual(kwargs["json"], {"json_param": "value"})
        self.assertEqual(kwargs["data"], {"form_data": "value"})
        self.assertIn("timeout", kwargs)

    @patch("app.providers.services.api_request")
    def test_request_error_handling_rate_limit(self, mock_api_request):
        """Test the request_error_handling function with rate limiting."""
        mock_response = MagicMock()
        mock_response.status_code = 429  # Too many requests
        mock_response.headers = {"Retry-After": "5"}

        error = requests.exceptions.HTTPError("429 Too Many Requests")
        error.response = mock_response

        mock_api_request.return_value = {"data": "retry_success"}

        result = services.api_request(
            error,
            "TEST",
            "GET",
            "https://example.com/api",
            {"param": "value"},
            None,
            None,
        )

        mock_api_request.assert_called_once()

        self.assertEqual(result, {"data": "retry_success"})

    @patch("app.providers.igdb.cache.delete")
    def test_handle_error_igdb_unauthorized(
        self,
        mock_cache_delete,
    ):
        """Test the handle_error function with IGDB unauthorized error."""
        mock_response = MagicMock()
        mock_response.status_code = 401  # Unauthorized

        error = requests.exceptions.HTTPError("401 Unauthorized")
        error.response = mock_response

        result = igdb.handle_error(error)

        mock_cache_delete.assert_called_once_with("igdb_access_token")

        self.assertEqual(result, {"retry": True})

    def test_handle_error_igdb_bad_request(self):
        """Test the handle_error function with IGDB bad request error."""
        mock_response = MagicMock()
        mock_response.status_code = 400  # Bad Request
        mock_response.json.return_value = {"message": "Invalid query"}

        error = requests.exceptions.HTTPError("400 Bad Request")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            igdb.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.IGDB.value)

    def test_handle_error_tmdb_unauthorized(self):
        """Test the handle_error function with TMDB unauthorized error."""
        mock_response = MagicMock()
        mock_response.status_code = 401  # Unauthorized
        mock_response.json.return_value = {"status_message": "Invalid API key"}

        error = requests.exceptions.HTTPError("401 Unauthorized")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            tmdb.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.TMDB.value)

    def test_handle_error_mal_forbidden(self):
        """Test the handle_error function with MAL forbidden error."""
        mock_response = MagicMock()
        mock_response.status_code = 403  # Forbidden
        mock_response.json.return_value = {"message": "Forbidden"}

        error = requests.exceptions.HTTPError("403 Forbidden")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            mal.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.MAL.value)

    def test_provider_api_error_without_response(self):
        """Test ProviderAPIError with network errors that have no response."""
        error = requests.exceptions.ConnectionError("Connection aborted")

        exception = services.ProviderAPIError(Sources.OPENLIBRARY.value, error)

        self.assertEqual(exception.provider, Sources.OPENLIBRARY.value)
        self.assertIsNone(exception.status_code)
        self.assertIn("Open Library API (network error)", str(exception))

    @patch("app.providers.mal.anime")
    def test_get_media_metadata_anime(self, mock_anime):
        """Test the get_media_metadata function for anime."""
        mock_anime.return_value = {"title": "Test Anime"}

        result = services.get_media_metadata(
            MediaTypes.ANIME.value,
            "1",
            Sources.MAL.value,
        )

        self.assertEqual(result, {"title": "Test Anime"})

        mock_anime.assert_called_once_with("1")

    @patch("app.providers.tmdb.movie")
    def test_get_media_metadata_anime_tmdb(self, mock_movie):
        """Test get_media_metadata routes TMDB-sourced anime (movies) to TMDB.

        tmdb.movie() always stamps media_type=MOVIE on its result (it's shared
        with the plain-Movie retriever) - the anime retriever must override
        that back to ANIME, or every URL/lookup built from this dict downstream
        (e.g. the track modal) resolves against the wrong model.
        """
        mock_movie.return_value = {
            "title": "Perfect Blue",
            "media_type": MediaTypes.MOVIE.value,
        }

        result = services.get_media_metadata(
            MediaTypes.ANIME.value,
            "10494",
            Sources.TMDB.value,
        )

        self.assertEqual(
            result,
            {"title": "Perfect Blue", "media_type": MediaTypes.ANIME.value},
        )

        mock_movie.assert_called_once_with("10494")

    @patch("app.providers.mangaupdates.manga")
    def test_get_media_metadata_manga_mangaupdates(self, mock_manga):
        """Test the get_media_metadata function for manga from MangaUpdates."""
        mock_manga.return_value = {"title": "Test Manga"}

        result = services.get_media_metadata(
            MediaTypes.MANGA.value,
            "1",
            Sources.MANGAUPDATES.value,
        )

        self.assertEqual(result, {"title": "Test Manga"})

        mock_manga.assert_called_once_with("1")

    @patch("app.providers.mal.manga")
    def test_get_media_metadata_manga_mal(self, mock_manga):
        """Test the get_media_metadata function for manga from MAL."""
        mock_manga.return_value = {"title": "Test Manga"}

        result = services.get_media_metadata(
            MediaTypes.MANGA.value,
            "1",
            Sources.MAL.value,
        )

        self.assertEqual(result, {"title": "Test Manga"})

        mock_manga.assert_called_once_with("1")

    @patch("app.providers.tmdb.tv")
    def test_get_media_metadata_tv(self, mock_tv):
        """Test the get_media_metadata function for TV shows."""
        mock_tv.return_value = {"title": "Test TV"}

        result = services.get_media_metadata(
            MediaTypes.TV.value,
            "1",
            Sources.TMDB.value,
        )

        self.assertEqual(result, {"title": "Test TV"})

        mock_tv.assert_called_once_with("1")

    @patch("app.providers.tmdb.tv_with_seasons")
    def test_get_media_metadata_tv_with_seasons(self, mock_tv_with_seasons):
        """Test the get_media_metadata function for TV shows with seasons."""
        mock_tv_with_seasons.return_value = {"title": "Test TV with Seasons"}

        result = services.get_media_metadata(
            "tv_with_seasons",
            "1",
            Sources.TMDB.value,
            season_numbers=[1, 2],
        )

        self.assertEqual(result, {"title": "Test TV with Seasons"})

        mock_tv_with_seasons.assert_called_once_with("1", [1, 2])

    @patch("app.providers.tmdb.tv_with_seasons")
    def test_get_media_metadata_season(self, mock_tv_with_seasons):
        """Test the get_media_metadata function for TV seasons."""
        mock_tv_with_seasons.return_value = {
            "season/1": {"title": "Test Season"},
        }

        result = services.get_media_metadata(
            MediaTypes.SEASON.value,
            "1",
            Sources.TMDB.value,
            season_numbers=[1],
        )

        self.assertEqual(result, {"title": "Test Season"})

        mock_tv_with_seasons.assert_called_once_with("1", [1])

    @patch("app.providers.tmdb.episode")
    def test_get_media_metadata_episode(self, mock_episode):
        """Test the get_media_metadata function for TV episodes."""
        mock_episode.return_value = {"title": "Test Episode"}

        result = services.get_media_metadata(
            MediaTypes.EPISODE.value,
            "1",
            Sources.TMDB.value,
            season_numbers=[1],
            episode_number="2",
        )

        self.assertEqual(result, {"title": "Test Episode"})

        mock_episode.assert_called_once_with("1", 1, "2")

    @patch("app.providers.tmdb.movie")
    def test_get_media_metadata_movie(self, mock_movie):
        """Test the get_media_metadata function for movies."""
        mock_movie.return_value = {"title": "Test Movie"}

        result = services.get_media_metadata(
            MediaTypes.MOVIE.value,
            "1",
            Sources.TMDB.value,
        )

        self.assertEqual(result, {"title": "Test Movie"})

        mock_movie.assert_called_once_with("1")

    @patch("app.providers.igdb.game")
    def test_get_media_metadata_game(self, mock_game):
        """Test the get_media_metadata function for games."""
        mock_game.return_value = {"title": "Test Game"}

        result = services.get_media_metadata(
            MediaTypes.GAME.value,
            "1",
            Sources.IGDB.value,
        )

        self.assertEqual(result, {"title": "Test Game"})

        mock_game.assert_called_once_with("1")

    @patch("app.providers.comicvine.comic")
    def test_get_media_metadata_comic(self, mock_comic):
        """Test the get_media_metadata function for comics."""
        mock_comic.return_value = {"title": "Test Comic"}

        result = services.get_media_metadata(
            MediaTypes.COMIC.value,
            "1",
            Sources.COMICVINE.value,
        )

        self.assertEqual(result, {"title": "Test Comic"})

        mock_comic.assert_called_once_with("1")

    @patch("app.providers.openlibrary.book")
    def test_get_media_metadata_book(self, mock_book):
        """Test the get_media_metadata function for books."""
        mock_book.return_value = {"title": "Test Book"}

        result = services.get_media_metadata(
            MediaTypes.BOOK.value,
            "1",
            Sources.OPENLIBRARY.value,
        )

        self.assertEqual(result, {"title": "Test Book"})

        mock_book.assert_called_once_with("1")

    @patch("app.providers.manual.metadata")
    def test_get_media_metadata_manual(self, mock_metadata):
        """Test the get_media_metadata function for manual media."""
        mock_metadata.return_value = {"title": "Test Manual"}

        result = services.get_media_metadata(
            MediaTypes.MOVIE.value,
            "1",
            Sources.MANUAL.value,
        )

        self.assertEqual(result, {"title": "Test Manual"})

        mock_metadata.assert_called_once_with("1", MediaTypes.MOVIE.value)

    @patch("app.providers.manual.season")
    def test_get_media_metadata_manual_season(self, mock_season):
        """Test the get_media_metadata function for manual seasons."""
        mock_season.return_value = {"title": "Test Manual Season"}

        result = services.get_media_metadata(
            MediaTypes.SEASON.value,
            "1",
            Sources.MANUAL.value,
            season_numbers=[1],
        )

        self.assertEqual(result, {"title": "Test Manual Season"})

        mock_season.assert_called_once_with("1", 1)

    @patch("app.providers.manual.episode")
    def test_get_media_metadata_manual_episode(self, mock_episode):
        """Test the get_media_metadata function for manual episodes."""
        mock_episode.return_value = {"title": "Test Manual Episode"}

        result = services.get_media_metadata(
            MediaTypes.EPISODE.value,
            "1",
            Sources.MANUAL.value,
            season_numbers=[1],
            episode_number="2",
        )

        self.assertEqual(result, {"title": "Test Manual Episode"})

        mock_episode.assert_called_once_with("1", 1, "2")

    @patch("app.providers.tmdb.episode")
    def test_get_media_metadata_tmdb_episode_not_found(self, mock_episode):
        """Test the get_media_metadata function for TMDB episodes that don't exist."""
        mock_response = type(
            "Response",
            (),
            {"status_code": 404, "text": "Episode not found"},
        )()
        mock_error = type("Error", (), {"response": mock_response})()
        mock_episode.side_effect = services.ProviderAPIError(
            Sources.TMDB.value,
            mock_error,
        )

        with self.assertRaises(services.ProviderAPIError) as cm:
            services.get_media_metadata(
                MediaTypes.EPISODE.value,
                "1396",
                Sources.TMDB.value,
                season_numbers=[1],
                episode_number="3",
            )

        self.assertEqual(cm.exception.provider, Sources.TMDB.value)

        mock_episode.assert_called_once_with("1396", 1, "3")

    @patch("app.providers.hardcover.book")
    def test_get_media_metadata_hardcover_book(self, mock_book):
        """Test the get_media_metadata function for books from Hardcover."""
        mock_book.return_value = {"title": "Test Hardcover Book"}

        result = services.get_media_metadata(
            MediaTypes.BOOK.value,
            "1",
            Sources.HARDCOVER.value,
        )

        self.assertEqual(result, {"title": "Test Hardcover Book"})

        mock_book.assert_called_once_with("1")

    @patch("app.providers.services.anime_metadata.series")
    def test_get_media_metadata_dispatches_anime_series_to_anime_metadata(
        self,
        mock_series,
    ):
        """Test ANIME_SERIES media type dispatches to anime_metadata.series()."""
        mock_series.return_value = {"title": "Test"}

        result = services.get_media_metadata(
            MediaTypes.ANIME_SERIES.value,
            "305074",
            Sources.TVDB.value,
        )

        self.assertEqual(result, {"title": "Test"})
        mock_series.assert_called_once_with("305074")

    @patch("app.providers.services.anime_metadata.series_with_seasons")
    def test_get_media_metadata_dispatches_anime_series_with_seasons(
        self,
        mock_series_with_seasons,
    ):
        """Test the anime_series_with_seasons key dispatches correctly."""
        mock_series_with_seasons.return_value = {"season/1": {}}

        result = services.get_media_metadata(
            "anime_series_with_seasons",
            "305074",
            Sources.TVDB.value,
            season_numbers=[1],
        )

        self.assertEqual(result, {"season/1": {}})
        mock_series_with_seasons.assert_called_once_with("305074", [1])

    @patch("app.providers.services.anime_metadata.series_with_seasons")
    def test_get_media_metadata_dispatches_anime_season(self, mock_series_with_seasons):
        """Test ANIME_SEASON media type extracts the right season key."""
        mock_series_with_seasons.return_value = {"season/2": {"title": "Test S2"}}

        result = services.get_media_metadata(
            MediaTypes.ANIME_SEASON.value,
            "305074",
            Sources.TVDB.value,
            season_numbers=[2],
        )

        self.assertEqual(result, {"title": "Test S2"})

    @patch("app.providers.services.anime_metadata.episode")
    def test_get_media_metadata_dispatches_anime_episode(self, mock_episode):
        """Test ANIME_EPISODE media type dispatches to anime_metadata.episode()."""
        mock_episode.return_value = {"episode_title": "Origin"}

        result = services.get_media_metadata(
            MediaTypes.ANIME_EPISODE.value,
            "305074",
            Sources.TVDB.value,
            season_numbers=[1],
            episode_number=1,
        )

        self.assertEqual(result, {"episode_title": "Origin"})
        mock_episode.assert_called_once_with("305074", 1, 1)

    @patch("app.providers.mal.search")
    def test_search_anime(self, mock_search):
        """Test the search function for anime."""
        mock_search.return_value = [{"title": "Test Anime"}]

        result = services.search(MediaTypes.ANIME.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Anime"}])

        mock_search.assert_called_once_with(MediaTypes.ANIME.value, "test", 1)

    @patch("app.providers.mangaupdates.search")
    def test_search_manga_mangaupdates(self, mock_search):
        """Test the search function for manga from MangaUpdates."""
        mock_search.return_value = [{"title": "Test Manga"}]

        result = services.search(
            MediaTypes.MANGA.value,
            "test",
            1,
            source=Sources.MANGAUPDATES.value,
        )

        self.assertEqual(result, [{"title": "Test Manga"}])

        mock_search.assert_called_once_with("test", 1)

    @patch("app.providers.mal.search")
    def test_search_manga_mal(self, mock_search):
        """Test the search function for manga from MAL."""
        mock_search.return_value = [{"title": "Test Manga"}]

        result = services.search(MediaTypes.MANGA.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Manga"}])

        mock_search.assert_called_once_with(MediaTypes.MANGA.value, "test", 1)

    @patch("app.providers.tmdb.search")
    def test_search_tv(self, mock_search):
        """Test the search function for TV shows."""
        mock_search.return_value = [{"title": "Test TV"}]

        result = services.search(MediaTypes.TV.value, "test", 1)

        self.assertEqual(result, [{"title": "Test TV"}])

        mock_search.assert_called_once_with(MediaTypes.TV.value, "test", 1)

    @patch("app.providers.tmdb.search")
    def test_search_movie(self, mock_search):
        """Test the search function for movies."""
        mock_search.return_value = [{"title": "Test Movie"}]

        result = services.search(MediaTypes.MOVIE.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Movie"}])

        mock_search.assert_called_once_with(MediaTypes.MOVIE.value, "test", 1)

    @patch("app.providers.tvdb.search")
    def test_search_anime_series(self, mock_search):
        """Test the search function for TVDB-backed anime series."""
        mock_search.return_value = [{"title": "Test Anime Series"}]

        result = services.search(MediaTypes.ANIME_SERIES.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Anime Series"}])

        mock_search.assert_called_once_with("test", 1)

    @patch("app.providers.igdb.search")
    def test_search_game(self, mock_search):
        """Test the search function for games."""
        mock_search.return_value = [{"title": "Test Game"}]

        result = services.search(MediaTypes.GAME.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Game"}])

        mock_search.assert_called_once_with("test", 1)

    @patch("app.providers.hardcover.search")
    def test_search_hardcover_book(self, mock_search):
        """Test the search function for books from Hardcover."""
        mock_search.return_value = [{"title": "Test Hardcover Book"}]

        result = services.search(
            MediaTypes.BOOK.value,
            "test",
            1,
            source=Sources.HARDCOVER.value,
        )

        self.assertEqual(result, [{"title": "Test Hardcover Book"}])

        mock_search.assert_called_once_with("test", 1)

    @patch("app.providers.openlibrary.search")
    def test_search_openlibrary_book(self, mock_search):
        """Test the search function for books."""
        mock_search.return_value = [{"title": "Test Book"}]

        result = services.search(
            MediaTypes.BOOK.value,
            "test",
            1,
            source=Sources.OPENLIBRARY.value,
        )

        self.assertEqual(result, [{"title": "Test Book"}])

        mock_search.assert_called_once_with("test", 1)

    @patch("app.providers.comicvine.search")
    def test_search_comic(self, mock_search):
        """Test the search function for comics."""
        mock_search.return_value = [{"title": "Test Comic"}]

        result = services.search(MediaTypes.COMIC.value, "test", 1)

        self.assertEqual(result, [{"title": "Test Comic"}])

        mock_search.assert_called_once_with("test", 1)


def _rate_limited_response(retry_after):
    response = MagicMock()
    response.status_code = 429
    response.headers = {"Retry-After": retry_after}
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(
        "429 Too Many Requests",
        response=response,
    )
    return response


class ApiRequestFailureTests(TestCase):
    """api_request turns transport failures into ProviderAPIError."""

    @patch("app.providers.services.session.get")
    def test_timeout_raises_provider_api_error(self, mock_get):
        """A timeout becomes a ProviderAPIError without a status code."""
        mock_get.side_effect = requests.exceptions.Timeout("read timed out")

        with self.assertRaises(services.ProviderAPIError) as cm:
            services.api_request(Sources.TMDB.value, "GET", "https://example.com")

        self.assertIsNone(cm.exception.status_code)
        self.assertIn("network error", str(cm.exception))

    @patch("app.providers.services.session.get")
    def test_connection_error_raises_provider_api_error(self, mock_get):
        """A connection error becomes a ProviderAPIError."""
        mock_get.side_effect = requests.exceptions.ConnectionError("refused")

        with self.assertRaises(services.ProviderAPIError):
            services.api_request(Sources.TMDB.value, "GET", "https://example.com")

    @patch("app.providers.services.session.get")
    def test_invalid_json_raises_provider_api_error(self, mock_get):
        """An unparseable JSON body becomes a ProviderAPIError."""
        response = MagicMock()
        response.json.side_effect = requests.exceptions.JSONDecodeError(
            "Expecting value",
            "<html>",
            0,
        )
        mock_get.return_value = response

        with self.assertRaises(services.ProviderAPIError):
            services.api_request(Sources.TMDB.value, "GET", "https://example.com")

    @patch("app.providers.services.session.get")
    def test_invalid_xml_raises_provider_api_error(self, mock_get):
        """An unparseable XML body becomes a ProviderAPIError."""
        response = MagicMock()
        response.text = "<not xml"
        mock_get.return_value = response

        with self.assertRaises(services.ProviderAPIError):
            services.api_request(
                Sources.BGG.value,
                "GET",
                "https://example.com",
                response_format="xml",
            )

    @patch("app.providers.services.session.get")
    def test_http_error_still_passes_through(self, mock_get):
        """Providers map HTTP errors themselves in their handle_error."""
        response = MagicMock()
        response.status_code = 401
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            "401",
            response=response,
        )
        mock_get.return_value = response

        with self.assertRaises(requests.exceptions.HTTPError):
            services.api_request(Sources.TMDB.value, "GET", "https://example.com")

    def test_network_error_log_redacts_query_string(self):
        """API keys in the request URL never reach the log."""
        error = requests.exceptions.ConnectionError(
            "Max retries exceeded with url: /3/movie/1?api_key=SECRET123&x=1",
        )

        with self.assertLogs("app.providers.services", level="ERROR") as logs:
            services.ProviderAPIError(Sources.TMDB.value, error)

        self.assertNotIn("SECRET123", "\n".join(logs.output))


class ApiRequestRateLimitTests(TestCase):
    """429 handling retries a bounded number of times with a bounded wait."""

    @patch("app.providers.services.time.sleep")
    @patch("app.providers.services.session.get")
    def test_retries_then_succeeds(self, mock_get, _mock_sleep):
        """A 429 followed by a 200 returns the 200's body."""
        ok = MagicMock()
        ok.json.return_value = {"data": "ok"}
        mock_get.side_effect = [_rate_limited_response("1"), ok]

        result = services.api_request(Sources.TMDB.value, "GET", "https://x.test")

        self.assertEqual(result, {"data": "ok"})
        self.assertEqual(mock_get.call_count, 2)

    @patch("app.providers.services.time.sleep")
    @patch("app.providers.services.session.get")
    def test_gives_up_after_max_attempts(self, mock_get, _mock_sleep):
        """A provider that keeps answering 429 is not retried forever."""
        mock_get.return_value = _rate_limited_response("1")

        with self.assertRaises(requests.exceptions.HTTPError):
            services.api_request(Sources.TMDB.value, "GET", "https://x.test")

        self.assertEqual(mock_get.call_count, services.RATE_LIMIT_MAX_ATTEMPTS)

    @patch("app.providers.services.time.sleep")
    @patch("app.providers.services.session.get")
    def test_long_retry_after_is_capped(self, mock_get, mock_sleep):
        """An hour-long Retry-After does not block a worker for an hour."""
        ok = MagicMock()
        ok.json.return_value = {}
        mock_get.side_effect = [_rate_limited_response("3600"), ok]

        services.api_request(Sources.COMICVINE.value, "GET", "https://x.test")

        waited = mock_sleep.call_args.args[0]
        self.assertLessEqual(waited, services.RATE_LIMIT_MAX_WAIT_SECONDS)

    @patch("app.providers.services.time.sleep")
    @patch("app.providers.services.session.get")
    def test_http_date_retry_after_does_not_crash(self, mock_get, _mock_sleep):
        """Retry-After may be an HTTP-date instead of seconds."""
        ok = MagicMock()
        ok.json.return_value = {"data": "ok"}
        mock_get.side_effect = [
            _rate_limited_response("Wed, 21 Oct 2015 07:28:00 GMT"),
            ok,
        ]

        result = services.api_request(Sources.TMDB.value, "GET", "https://x.test")

        self.assertEqual(result, {"data": "ok"})
