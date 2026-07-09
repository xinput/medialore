from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.test import TestCase, override_settings

from app.converters import MediaTypeChecker
from app.helpers import (
    build_absolute_app_url,
    enrich_items_with_user_data,
    find_next_episode,
    form_error_messages,
    get_configured_app_url,
    merged_anime_media_type,
    minutes_to_hhmm,
    model_exists,
    redirect_back,
)
from app.models import (
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)


class HelpersTest(TestCase):
    """Test helper functions."""

    def test_minutes_to_hhmm(self):
        """Test conversion of minutes to HH:MM format."""
        # Test minutes only
        self.assertEqual(minutes_to_hhmm(30), "30min")

        # Test hours and minutes
        self.assertEqual(minutes_to_hhmm(90), "1h 30min")
        self.assertEqual(minutes_to_hhmm(125), "2h 05min")

        # Test zero
        self.assertEqual(minutes_to_hhmm(0), "0min")

    @override_settings(URLS=["https://yamtrack.example.com:8924"])
    def test_get_configured_app_url_from_urls(self):
        """Test configured public origin from URLS."""
        self.assertEqual(
            get_configured_app_url(),
            "https://yamtrack.example.com:8924",
        )

    @override_settings(URLS=["https://yamtrack.example.com"])
    def test_build_absolute_app_url_uses_configured_origin(self):
        """Test absolute URL construction behind reverse proxies."""
        request = MagicMock()

        result = build_absolute_app_url(request, "/import/trakt/private")

        self.assertEqual(result, "https://yamtrack.example.com/import/trakt/private")
        request.build_absolute_uri.assert_not_called()

    @override_settings(URLS=[])
    def test_build_absolute_app_url_falls_back_to_request(self):
        """Test request-based absolute URL construction without URLS."""
        request = MagicMock()
        request.build_absolute_uri.return_value = (
            "http://testserver/import/trakt/private"
        )

        result = build_absolute_app_url(request, "/import/trakt/private")

        self.assertEqual(result, "http://testserver/import/trakt/private")
        request.build_absolute_uri.assert_called_once_with("/import/trakt/private")

    @patch("app.helpers.url_has_allowed_host_and_scheme")
    @patch("app.helpers.HttpResponseRedirect")
    @patch("app.helpers.redirect")
    def test_redirect_back_with_next(self, _, mock_http_redirect, mock_url_check):
        """Test redirect_back with a 'next' parameter."""
        mock_url_check.return_value = True
        mock_http_redirect.return_value = "redirected"

        request = MagicMock()
        request.GET = {"next": "http://example.com/path?page=2&sort=name"}

        result = redirect_back(request)

        # Check that we redirected to the URL without the page parameter
        mock_http_redirect.assert_called_once()
        redirect_url = mock_http_redirect.call_args[0][0]
        self.assertEqual(redirect_url, "http://example.com/path?sort=name")
        self.assertEqual(result, "redirected")

    @patch("app.helpers.url_has_allowed_host_and_scheme")
    @patch("app.helpers.redirect")
    def test_redirect_back_without_next(self, mock_redirect, mock_url_check):
        """Test redirect_back without a 'next' parameter."""
        mock_url_check.return_value = False
        mock_redirect.return_value = "home_redirect"

        request = MagicMock()
        request.GET = {}

        result = redirect_back(request)

        mock_redirect.assert_called_once_with("home")
        self.assertEqual(result, "home_redirect")

    @patch("app.helpers.messages")
    def test_form_error_messages(self, mock_messages):
        """Test form_error_messages function."""
        form = MagicMock()
        form.errors = {
            "title": ["This field is required."],
            "release_date": ["Enter a valid date."],
        }
        request = HttpRequest()

        form_error_messages(form, request)

        # Check that error messages were added
        self.assertEqual(mock_messages.error.call_count, 2)
        mock_messages.error.assert_any_call(request, "Title: This field is required.")
        mock_messages.error.assert_any_call(
            request,
            "Release Date: Enter a valid date.",
        )


class EnrichItemsWithUserDataTest(TestCase):
    """Test the enrich_items_with_user_data function."""

    def setUp(self):
        """Set up test data."""
        self.credentials = {"username": "test", "password": "testpass"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.request = MagicMock()
        self.request.user = self.user

        # Create test items in the database
        self.movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/movie.jpg",
        )

        self.season_item = Item.objects.create(
            media_id="67890",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            image="http://example.com/show.jpg",
            season_number=1,
        )

        # Create user tracking data for the movie
        self.movie_media = Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )

    def test_enrich_items_with_user_data(self):
        """Test enriching items with multiple scenarios."""
        raw_items = [
            # Scenario 1: Existing movie with user tracking data
            {
                "media_id": "238",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
                "release_date": "2023-01-01",
                "rating": 8.5,
                "genre": "Action",
            },
            # Scenario 2: Existing season without user tracking data
            {
                "media_id": "67890",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.SEASON.value,
                "title": "Test TV Show",
                "season_title": "Season 1",
                "season_number": 1,
                "image": "http://example.com/show.jpg",
            },
            # Scenario 3: Non-existent item (raw data only)
            {
                "media_id": "99999",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
                "description": "This movie doesn't exist in our database",
            },
        ]

        enriched_items = enrich_items_with_user_data(self.request, raw_items, "test")
        self.assertEqual(len(enriched_items), 3)

        # Scenario 1: Existing movie with user tracking data
        movie_enriched = enriched_items[0]
        self.assertEqual(movie_enriched["media"], self.movie_media)
        self.assertEqual(movie_enriched["item"]["title"], "Test Movie")
        self.assertEqual(movie_enriched["item"]["media_id"], "238")
        # Verify additional properties are preserved
        self.assertEqual(movie_enriched["item"]["release_date"], "2023-01-01")
        self.assertEqual(movie_enriched["item"]["rating"], 8.5)
        self.assertEqual(movie_enriched["item"]["genre"], "Action")

        # Scenario 2: Existing season without user tracking data
        season_enriched = enriched_items[1]
        self.assertEqual(
            season_enriched["media"],
            None,
        )  # No user tracking for this season
        self.assertEqual(
            season_enriched["item"]["season_title"],
            "Season 1",
        )  # Should use season_title
        self.assertEqual(season_enriched["item"]["season_number"], 1)

        # Scenario 3: Non-existent movie (raw data)
        unknown_movie_enriched = enriched_items[2]
        self.assertEqual(
            unknown_movie_enriched["item"]["media_id"],
            raw_items[2]["media_id"],
        )
        self.assertEqual(unknown_movie_enriched["media"], None)
        self.assertEqual(unknown_movie_enriched["item"]["title"], "Unknown Movie")
        self.assertEqual(unknown_movie_enriched["item"]["media_id"], "99999")
        self.assertEqual(
            unknown_movie_enriched["item"]["description"],
            "This movie doesn't exist in our database",
        )

    @patch("app.providers.tvdb.get_series_episodes")
    def test_enrich_items_with_user_data_scopes_animeseason_by_season_number(
        self,
        mock_get_series_episodes,
    ):
        """Test ANIME_SEASON items are matched per season_number, not collapsed."""
        mock_get_series_episodes.return_value = []

        series_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Tokyo Ghoul",
        )
        series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)

        season1_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
            title="Tokyo Ghoul",
        )
        season1 = AnimeSeason(
            item=season1_item,
            related_series=series,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        AnimeSeason.save_base(season1)

        season2_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=2,
            title="Tokyo Ghoul",
        )
        season2 = AnimeSeason(
            item=season2_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(season2)

        raw_items = [
            {
                "media_id": "600",
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SEASON.value,
                "title": "Tokyo Ghoul",
                "season_title": "Season 1",
                "season_number": 1,
                "image": "http://example.com/s1.jpg",
            },
            {
                "media_id": "600",
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SEASON.value,
                "title": "Tokyo Ghoul",
                "season_title": "Season 2",
                "season_number": 2,
                "image": "http://example.com/s2.jpg",
            },
        ]

        enriched_items = enrich_items_with_user_data(self.request, raw_items, "test")

        self.assertEqual(enriched_items[0]["media"], season1)
        self.assertEqual(enriched_items[1]["media"], season2)

    def test_hide_completed_recommendations_enabled(self):
        """Test that completed items are hidden when preference is enabled."""
        self.user.hide_completed_recommendations = True
        self.user.save()

        raw_items = [
            {
                "media_id": "238",  # This is our completed movie
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
            },
            {
                "media_id": "99999",  # Not tracked
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
            },
        ]

        # When section is "recommendations", completed items should be hidden
        enriched_items = enrich_items_with_user_data(
            self.request, raw_items, "recommendations"
        )
        self.assertEqual(len(enriched_items), 1)
        self.assertEqual(enriched_items[0]["item"]["media_id"], "99999")

    def test_hide_completed_recommendations_disabled(self):
        """Test that completed items are shown when preference is disabled."""
        self.user.hide_completed_recommendations = False
        self.user.save()

        raw_items = [
            {
                "media_id": "238",  # This is our completed movie
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
            },
            {
                "media_id": "99999",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
            },
        ]

        # With preference disabled, all items should be returned
        enriched_items = enrich_items_with_user_data(
            self.request, raw_items, "recommendations"
        )
        self.assertEqual(len(enriched_items), 2)

    def test_model_exists_returns_true_for_real_model(self):
        """Test model_exists returns True for a model that's actually registered."""
        self.assertTrue(model_exists("app", "movie"))

    def test_model_exists_returns_false_for_missing_model(self):
        """Test model_exists returns False for a model that doesn't exist."""
        self.assertFalse(model_exists("app", "not_a_real_model_at_all"))

    def test_media_type_checker_regex_includes_anime_series_types(self):
        """Test MediaTypeChecker's URL regex includes the TVDB-backed anime types."""
        self.assertIn("animeseries", MediaTypeChecker.regex)
        self.assertIn("animeseason", MediaTypeChecker.regex)
        self.assertIn("animeepisode", MediaTypeChecker.regex)
        self.assertIn("movie", MediaTypeChecker.regex)

    def test_find_next_episode(self):
        """Test the find_next_episode function."""
        episodes_metadata = [
            {"episode_number": 1, "title": "Episode 1"},
            {"episode_number": 2, "title": "Episode 2"},
            {"episode_number": 3, "title": "Episode 3"},
        ]

        next_episode = find_next_episode(1, episodes_metadata)
        self.assertEqual(next_episode, 2)

        next_episode = find_next_episode(3, episodes_metadata)
        self.assertIsNone(next_episode)

        next_episode = find_next_episode(5, episodes_metadata)
        self.assertIsNone(next_episode)

    def test_merged_anime_media_type_maps_animeseries_to_anime(self):
        """Test merged_anime_media_type collapses ANIME_SERIES into ANIME."""
        self.assertEqual(
            merged_anime_media_type(MediaTypes.ANIME_SERIES.value),
            MediaTypes.ANIME.value,
        )

    def test_merged_anime_media_type_leaves_other_types_unchanged(self):
        """Test merged_anime_media_type passes through any other media type as-is."""
        self.assertEqual(
            merged_anime_media_type(MediaTypes.ANIME.value),
            MediaTypes.ANIME.value,
        )
        self.assertEqual(
            merged_anime_media_type(MediaTypes.MOVIE.value),
            MediaTypes.MOVIE.value,
        )
