"""Tests for the Discover one-click "+ Planning" endpoint."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from app.discover.rows import Card
from app.models import (
    TV,
    Anime,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers.services import ProviderAPIError

METADATA = {
    "title": "Some Title",
    "image": "http://example.com/image.jpg",
    "max_progress": 1,
    "related": {
        "seasons": [
            {"season_number": 0, "image": ""},
            {"season_number": 1, "image": "http://example.com/s1.jpg"},
            {"season_number": 2, "image": "http://example.com/s2.jpg"},
        ],
    },
}

ANIME_INDEX = {
    "movie:129": (Sources.MAL.value, MediaTypes.ANIME.value, "199"),
    "tv:65930": (Sources.TVDB.value, MediaTypes.ANIME_SERIES.value, "305074"),
}


@patch("app.providers.services.get_media_metadata", return_value=METADATA)
@patch("app.discover.anime.anime_index", return_value=ANIME_INDEX)
class DiscoverPlanTests(TestCase):
    """POST discover/plan adds an untracked title to Planning."""

    def setUp(self):
        """Create a user with anime enabled and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.user.anime_enabled = True
        self.user.save()
        self.client.login(**self.credentials)

    def plan(self, media_type, media_id):
        """POST to the planning endpoint."""
        return self.client.post(
            reverse("discover_plan"),
            {"media_type": media_type, "media_id": media_id},
        )

    def test_plan_creates_tmdb_movie_planning(self, _index, mock_metadata):
        """An unmapped movie is created as a TMDB Movie in Planning."""
        response = self.plan(MediaTypes.MOVIE.value, "603")

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.status, Status.PLANNING.value)
        self.assertEqual(movie.item.source, Sources.TMDB.value)
        self.assertEqual(movie.item.media_id, "603")
        self.assertEqual(movie.item.title, "Some Title")
        self.assertIsNone(movie.score)
        self.assertIsNone(movie.end_date)
        mock_metadata.assert_any_call(
            MediaTypes.MOVIE.value, "603", Sources.TMDB.value, [None]
        )
        self.assertContains(response, "✓ Planning")
        self.assertNotContains(response, "+ Planning")

    def test_plan_creates_tmdb_tv_planning(self, _index, _metadata):
        """An unmapped show is created as TMDB TV with its first season planned."""
        response = self.plan(MediaTypes.TV.value, "1399")

        self.assertEqual(response.status_code, 200)
        tv = TV.objects.get(user=self.user)
        self.assertEqual(tv.status, Status.PLANNING.value)
        self.assertEqual(tv.item.source, Sources.TMDB.value)
        season = Season.objects.get(user=self.user)
        self.assertEqual(season.item.season_number, 1)
        self.assertEqual(season.status, Status.PLANNING.value)
        self.assertContains(response, "✓ Planning")

    def test_plan_anime_movie_creates_mal_anime(self, _index, _metadata):
        """A mapped anime movie is created as MAL anime, not a TMDB movie."""
        response = self.plan(MediaTypes.MOVIE.value, "129")

        self.assertEqual(response.status_code, 200)
        anime = Anime.objects.get(user=self.user)
        self.assertEqual(anime.status, Status.PLANNING.value)
        self.assertEqual(anime.item.source, Sources.MAL.value)
        self.assertEqual(anime.item.media_type, MediaTypes.ANIME.value)
        self.assertEqual(anime.item.media_id, "199")
        self.assertFalse(Movie.objects.exists())
        self.assertContains(response, "✓ Planning")

    def test_plan_anime_show_creates_tvdb_animeseries(self, _index, _metadata):
        """A mapped anime show is created as a TVDB AnimeSeries."""
        response = self.plan(MediaTypes.TV.value, "65930")

        self.assertEqual(response.status_code, 200)
        series = AnimeSeries.objects.get(user=self.user)
        self.assertIsInstance(series, AnimeSeries)
        self.assertEqual(series.item.source, "tvdb")
        self.assertEqual(series.item.media_type, MediaTypes.ANIME_SERIES.value)
        self.assertEqual(series.item.media_id, "305074")
        self.assertEqual(series.status, Status.PLANNING.value)
        season = AnimeSeason.objects.get(user=self.user)
        self.assertEqual(season.related_series, series)
        self.assertEqual(season.status, Status.PLANNING.value)
        self.assertFalse(TV.objects.exists())
        self.assertContains(response, "✓ Planning")

    def test_plan_anime_disabled_uses_tmdb(self, _index, _metadata):
        """With anime disabled, a mapped title stays a TMDB movie."""
        self.user.anime_enabled = False
        self.user.save()

        self.plan(MediaTypes.MOVIE.value, "129")

        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.item.source, Sources.TMDB.value)
        self.assertFalse(Anime.objects.exists())

    def test_plan_mapping_unavailable_writes_nothing(self, mock_index, _metadata):
        """If the anime mapping cannot load, nothing is created under TMDB."""
        mock_index.side_effect = Exception("mapping down")

        for media_type, media_id in (
            (MediaTypes.MOVIE.value, "129"),
            (MediaTypes.TV.value, "65930"),
        ):
            with self.subTest(media_type=media_type):
                response = self.plan(media_type, media_id)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Couldn't add")
        self.assertFalse(Movie.objects.exists())
        self.assertFalse(TV.objects.exists())
        self.assertFalse(Anime.objects.exists())
        self.assertFalse(AnimeSeries.objects.exists())
        self.assertFalse(Item.objects.exists())

    def test_plan_anime_disabled_skips_mapping(self, mock_index, _metadata):
        """Anime-disabled users get a TMDB entry; the mapping is never loaded."""
        self.user.anime_enabled = False
        self.user.save()
        mock_index.side_effect = Exception("mapping down")

        response = self.plan(MediaTypes.MOVIE.value, "129")

        self.assertContains(response, "✓ Planning")
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.item.source, Sources.TMDB.value)
        mock_index.assert_not_called()

    def test_plan_twice_creates_one(self, _index, _metadata):
        """A second POST does not create a second entry."""
        self.plan(MediaTypes.MOVIE.value, "603")
        response = self.plan(MediaTypes.MOVIE.value, "603")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        self.assertContains(response, "Planning")
        self.assertNotContains(response, "+ Planning")

    def test_plan_existing_other_status_untouched(self, _index, mock_metadata):
        """An existing Completed entry stays Completed and is shown."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=9,
        )
        mock_metadata.reset_mock()

        response = self.plan(MediaTypes.MOVIE.value, "603")

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.score, 9)
        self.assertContains(response, "Completed")
        self.assertNotContains(response, "+ Planning")
        mock_metadata.assert_not_called()

    def test_plan_existing_tmdb_entry_blocks_anime_duplicate(self, _index, _meta):
        """A title tracked under its TMDB key is not re-added as anime."""
        item = Item.objects.create(
            media_id="129",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Spirited Away",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(item=item, user=self.user, status=Status.PAUSED.value)

        response = self.plan(MediaTypes.MOVIE.value, "129")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Anime.objects.exists())
        self.assertEqual(Movie.objects.get(user=self.user).status, "Paused")
        self.assertContains(response, "Paused")

    def test_plan_other_users_entry_does_not_count(self, _index, _metadata):
        """Another user's entry for the title does not block this user."""
        other_credentials = {"username": "other", "password": "12345"}
        other = get_user_model().objects.create_user(**other_credentials)
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(item=item, user=other, status=Status.COMPLETED.value)

        self.plan(MediaTypes.MOVIE.value, "603")

        self.assertEqual(
            Movie.objects.get(user=self.user).status, Status.PLANNING.value
        )

    def test_plan_rejects_bad_media_type(self, _index, mock_metadata):
        """Only movie and tv are accepted."""
        for media_type in ("anime", "season", "", "game"):
            with self.subTest(media_type=media_type):
                response = self.plan(media_type, "603")
                self.assertEqual(response.status_code, 400)
        mock_metadata.assert_not_called()
        self.assertFalse(Movie.objects.exists())

    def test_plan_rejects_bad_media_id(self, _index, mock_metadata):
        """A missing or non-numeric media_id is rejected."""
        for media_id in ("", "0", "abc", "-1", "1.5", "\uff16\uff10\uff13"):
            with self.subTest(media_id=media_id):
                response = self.plan(MediaTypes.MOVIE.value, media_id)
                self.assertEqual(response.status_code, 400)
        response = self.client.post(
            reverse("discover_plan"), {"media_type": MediaTypes.MOVIE.value}
        )
        self.assertEqual(response.status_code, 400)
        mock_metadata.assert_not_called()

    def test_plan_requires_post(self, _index, _metadata):
        """GET is not allowed."""
        response = self.client.get(reverse("discover_plan"))
        self.assertEqual(response.status_code, 405)

    def test_plan_provider_error_shows_retry(self, _index, mock_metadata):
        """A provider failure creates nothing and offers a retry button."""
        mock_metadata.side_effect = ProviderAPIError(
            Sources.TMDB.value, Exception("500")
        )

        response = self.plan(MediaTypes.TV.value, "1399")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Couldn't add")
        self.assertContains(response, f'hx-post="{reverse("discover_plan")}"')
        self.assertFalse(TV.objects.exists())
        self.assertFalse(Item.objects.exists())

    def test_plan_provider_error_in_season_rolls_back(self, _index, mock_metadata):
        """A failure while creating the planning season leaves no series."""
        mock_metadata.side_effect = [
            METADATA,
            ProviderAPIError(Sources.TMDB.value, Exception("500")),
        ]

        response = self.plan(MediaTypes.TV.value, "1399")

        self.assertContains(response, "Couldn't add")
        self.assertFalse(TV.objects.exists())
        self.assertFalse(Season.objects.exists())

    def test_plan_concurrent_create_shows_existing(self, _index, _metadata):
        """A duplicate created between check and save is reported, not a 500."""
        item = Item.objects.create(
            media_id="1399",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Game of Thrones",
            image="http://example.com/image.jpg",
        )
        TV.objects.create(item=item, user=self.user, status=Status.PLANNING.value)

        with patch(
            "app.views.discover._tracked_status",
            side_effect=[None, Status.PLANNING.value],
        ):
            response = self.plan(MediaTypes.TV.value, "1399")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertContains(response, "Tracked · Planning")

    def test_plan_integrity_error_without_entry_shows_retry(self, _index, _meta):
        """An IntegrityError with no entry to show renders the retry button."""
        with (
            patch(
                "app.views.discover.tracking.new_media_instance",
                side_effect=IntegrityError("boom"),
            ),
            self.assertLogs("app.views.discover", level="WARNING") as logs,
        ):
            response = self.plan(MediaTypes.MOVIE.value, "603")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Couldn't add")
        self.assertNotContains(response, "Tracked")
        (record,) = [r for r in logs.records if r.levelname == "WARNING"]
        self.assertIsNotNone(record.exc_info)
        self.assertFalse(Movie.objects.exists())

    def test_plan_normalises_leading_zeros(self, _index, _metadata):
        """A zero-padded id is stored under the canonical TMDB id."""
        self.plan(MediaTypes.MOVIE.value, "0603")

        self.assertEqual(Movie.objects.get(user=self.user).item.media_id, "603")


class DiscoverPlanButtonTests(TestCase):
    """The card's + Planning button posts to the endpoint over htmx."""

    def test_card_button_wired(self):
        """The rendered button carries hx-post, hx-vals and the CSRF header."""
        card = Card(
            media_type=MediaTypes.MOVIE.value,
            media_id="603",
            source=Sources.TMDB.value,
            title="The Matrix",
            image="",
        )
        html = render_to_string(
            "app/components/discover_card.html",
            {"card": card, "MediaTypes": MediaTypes, "csrf_token": "tok"},
        )

        self.assertIn(f'hx-post="{reverse("discover_plan")}"', html)
        self.assertIn('hx-swap="outerHTML"', html)
        self.assertIn('hx-disabled-elt="this"', html)
        self.assertIn('"media_type": "movie"', html)
        self.assertIn('"media_id": "603"', html)
        self.assertIn("X-CSRFToken", html)
        self.assertIn("+ Planning", html)
