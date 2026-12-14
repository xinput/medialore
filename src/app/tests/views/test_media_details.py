import re
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)


class MediaDetailsViewTests(TestCase):
    """Test the media details views."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    @patch("app.providers.services.get_media_metadata")
    def test_media_details_view(self, mock_get_metadata):
        """Test the media details view."""
        mock_get_metadata.return_value = {
            "media_id": "238",
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "overview": "Test overview",
            "release_date": "2023-01-01",
        }

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                    "title": "test-movie",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/media_details.html")

        self.assertIn("media", response.context)
        self.assertEqual(response.context["media"]["title"], "Test Movie")

        mock_get_metadata.assert_called_once_with(
            MediaTypes.MOVIE.value,
            "238",
            Sources.TMDB.value,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_repeat_cards_show_no_rating(self, mock_get_metadata):
        """Repeat cards in the history don't show a rating.

        The rating is one per item and lives on the YOUR SCORE card.
        """
        mock_get_metadata.return_value = {
            "media_id": "602",
            "title": "Independence Day",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
        }
        item = Item.objects.create(
            media_id="602",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Independence Day",
            image="http://example.com/image.jpg",
        )
        for _ in range(2):
            Movie.objects.create(
                item=item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "602",
                    "title": "independence-day",
                },
            ),
        )

        self.assertContains(response, "Show Repeats (1)")
        self.assertNotContains(response, "Not rated")

    @patch("app.providers.services.get_media_metadata")
    def test_media_details_hides_specials_when_enabled(self, mock_get_metadata):
        """Season 0 is excluded from the show page's related seasons when on."""
        self.user.hide_specials = True
        self.user.save(update_fields=["hide_specials"])

        mock_get_metadata.return_value = {
            "media_id": "1668",
            "title": "Test TV Show",
            "media_type": MediaTypes.TV.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "seasons": [
                    {
                        "season_number": 0,
                        "season_title": "Specials",
                        "title": "Specials",
                        "media_type": MediaTypes.SEASON.value,
                        "media_id": "1668",
                        "source": Sources.TMDB.value,
                        "image": "http://example.com/season0.jpg",
                    },
                    {
                        "season_number": 1,
                        "season_title": "Season 1",
                        "title": "Season 1",
                        "media_type": MediaTypes.SEASON.value,
                        "media_id": "1668",
                        "source": Sources.TMDB.value,
                        "image": "http://example.com/season1.jpg",
                    },
                ],
            },
        }

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "media_id": "1668",
                    "title": "test-tv-show",
                },
            ),
        )

        seasons = response.context["media"]["related"]["seasons"]
        season_numbers = [season["item"]["season_number"] for season in seasons]
        self.assertEqual(season_numbers, [1])

    @patch("app.providers.services.get_media_metadata")
    def test_media_details_shows_specials_by_default(self, mock_get_metadata):
        """Season 0 stays in the show page's related seasons when hide_specials is off."""  # noqa: E501, W505
        mock_get_metadata.return_value = {
            "media_id": "1668",
            "title": "Test TV Show",
            "media_type": MediaTypes.TV.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "seasons": [
                    {
                        "season_number": 0,
                        "season_title": "Specials",
                        "title": "Specials",
                        "media_type": MediaTypes.SEASON.value,
                        "media_id": "1668",
                        "source": Sources.TMDB.value,
                        "image": "http://example.com/season0.jpg",
                    },
                    {
                        "season_number": 1,
                        "season_title": "Season 1",
                        "title": "Season 1",
                        "media_type": MediaTypes.SEASON.value,
                        "media_id": "1668",
                        "source": Sources.TMDB.value,
                        "image": "http://example.com/season1.jpg",
                    },
                ],
            },
        }

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "media_id": "1668",
                    "title": "test-tv-show",
                },
            ),
        )

        seasons = response.context["media"]["related"]["seasons"]
        season_numbers = [season["item"]["season_number"] for season in seasons]
        self.assertEqual(season_numbers, [0, 1])

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.tmdb.process_episodes")
    def test_season_details_view(self, mock_process_episodes, mock_get_metadata):
        """Test the season details view."""
        self.user.obfuscate_unseen_episodes = True
        self.user.save(update_fields=["obfuscate_unseen_episodes"])

        mock_get_metadata.return_value = {
            "title": "Test TV Show",
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.TV.value,
            "image": "http://example.com/image.jpg",
            "season/1": {
                "title": "Season 1",
                "media_id": "1668",
                "media_type": MediaTypes.SEASON.value,
                "source": Sources.TMDB.value,
                "image": "http://example.com/season.jpg",
                "episodes": [],
            },
        }

        mock_process_episodes.return_value = [
            {
                "media_id": "1668",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.EPISODE.value,
                "season_number": 1,
                "episode_number": 1,
                "title": "Episode 1",
                "name": "Episode 1",
                "air_date": "2023-01-01",
                "watched": False,
            },
        ]

        response = self.client.get(
            reverse(
                "season_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "media_id": "1668",
                    "title": "test-tv-show",
                    "season_number": 1,
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/media_details.html")

        self.assertIn("media", response.context)
        self.assertEqual(response.context["media"]["title"], "Season 1")
        self.assertEqual(len(response.context["media"]["episodes"]), 1)
        self.assertContains(response, "line-clamp-1 blur cursor-pointer")

        mock_get_metadata.assert_called_once_with(
            "tv_with_seasons",
            "1668",
            Sources.TMDB.value,
            [1],
        )

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.tmdb.process_episodes")
    def test_season_details_hides_specials_when_enabled(
        self,
        _mock_process_episodes,
        mock_get_metadata,
    ):
        """Season 0 is excluded from the season switcher when hide_specials is on."""
        self.user.hide_specials = True
        self.user.save(update_fields=["hide_specials"])

        mock_get_metadata.return_value = {
            "title": "Test TV Show",
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.TV.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "seasons": [
                    {"season_number": 0, "season_title": "Specials"},
                    {"season_number": 1, "season_title": "Season 1"},
                ],
            },
            "season/1": {
                "title": "Season 1",
                "media_id": "1668",
                "media_type": MediaTypes.SEASON.value,
                "source": Sources.TMDB.value,
                "image": "http://example.com/season.jpg",
                "episodes": [],
            },
        }

        response = self.client.get(
            reverse(
                "season_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "media_id": "1668",
                    "title": "test-tv-show",
                    "season_number": 1,
                },
            ),
        )

        seasons = response.context["tv"]["related"]["seasons"]
        season_numbers = [season["season_number"] for season in seasons]
        self.assertEqual(season_numbers, [1])

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.tmdb.process_episodes")
    def test_season_details_shows_specials_by_default(
        self,
        _mock_process_episodes,
        mock_get_metadata,
    ):
        """Season 0 stays in the season switcher when hide_specials is off."""
        mock_get_metadata.return_value = {
            "title": "Test TV Show",
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.TV.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "seasons": [
                    {"season_number": 0, "season_title": "Specials"},
                    {"season_number": 1, "season_title": "Season 1"},
                ],
            },
            "season/1": {
                "title": "Season 1",
                "media_id": "1668",
                "media_type": MediaTypes.SEASON.value,
                "source": Sources.TMDB.value,
                "image": "http://example.com/season.jpg",
                "episodes": [],
            },
        }

        response = self.client.get(
            reverse(
                "season_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "media_id": "1668",
                    "title": "test-tv-show",
                    "season_number": 1,
                },
            ),
        )

        seasons = response.context["tv"]["related"]["seasons"]
        season_numbers = [season["season_number"] for season in seasons]
        self.assertEqual(season_numbers, [0, 1])

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.tvdb.process_episodes")
    def test_animeseason_details_view(self, mock_process_episodes, mock_get_metadata):
        """Test the season details view for a TVDB-backed AnimeSeries."""
        mock_get_metadata.return_value = {
            "title": "My Hero Academia",
            "media_id": "305074",
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.ANIME_SERIES.value,
            "image": "http://example.com/image.jpg",
            "season/1": {
                "title": "Season 1",
                "media_id": "305074",
                "media_type": MediaTypes.ANIME_SEASON.value,
                "source": Sources.TVDB.value,
                "image": "http://example.com/season.jpg",
                "episodes": [],
            },
        }

        mock_process_episodes.return_value = [
            {
                "media_id": "305074",
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_EPISODE.value,
                "season_number": 1,
                "episode_number": 1,
                "title": "Episode 1",
                "air_date": "2023-01-01",
                "history": [],
                "runtime": "24m",
                "runtime_minutes": 24,
            },
        ]

        response = self.client.get(
            reverse(
                "season_details",
                kwargs={
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.ANIME_SERIES.value,
                    "media_id": "305074",
                    "title": "test-anime",
                    "season_number": 1,
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/media_details.html")

        self.assertIn("media", response.context)
        self.assertEqual(response.context["media"]["title"], "Season 1")
        self.assertEqual(len(response.context["media"]["episodes"]), 1)
        self.assertIsNone(response.context["watch_providers"])
        self.assertEqual(response.context["media_type"], MediaTypes.ANIME_SEASON.value)

        mock_get_metadata.assert_called_once_with(
            "anime_series_with_seasons",
            "305074",
            Sources.TVDB.value,
            [1],
        )
        mock_process_episodes.assert_called_once()
        self.assertIn(
            "display: 'Anime', value: 'animeseries'",
            response.content.decode(),
        )

    @patch("app.providers.services.get_media_metadata")
    @patch("app.providers.tvdb.process_episodes")
    def test_animeseason_details_hides_specials_when_enabled(
        self,
        _mock_process_episodes,
        mock_get_metadata,
    ):
        """Season 0 is excluded from the anime season switcher when on."""
        self.user.hide_specials = True
        self.user.save(update_fields=["hide_specials"])

        mock_get_metadata.return_value = {
            "title": "My Hero Academia",
            "media_id": "305074",
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.ANIME_SERIES.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "seasons": [
                    {"season_number": 0, "season_title": "Specials"},
                    {"season_number": 1, "season_title": "Season 1"},
                ],
            },
            "season/1": {
                "title": "Season 1",
                "media_id": "305074",
                "media_type": MediaTypes.ANIME_SEASON.value,
                "source": Sources.TVDB.value,
                "image": "http://example.com/season.jpg",
                "episodes": [],
            },
        }

        response = self.client.get(
            reverse(
                "season_details",
                kwargs={
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.ANIME_SERIES.value,
                    "media_id": "305074",
                    "title": "test-anime",
                    "season_number": 1,
                },
            ),
        )

        seasons = response.context["tv"]["related"]["seasons"]
        season_numbers = [season["season_number"] for season in seasons]
        self.assertEqual(season_numbers, [1])

    @patch("app.providers.services.get_media_metadata")
    def test_media_details_refreshes_missing_item_image(self, mock_get_metadata):
        """Item.image is updated when missing and live metadata has one."""
        live_image = "http://example.com/fresh.jpg"
        mock_get_metadata.return_value = {
            "media_id": "238",
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": live_image,
            "max_progress": 1,
            "overview": "Test overview",
            "release_date": "2023-01-01",
        }

        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image=settings.IMG_NONE,
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                    "title": "test-movie",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        item.refresh_from_db()
        self.assertEqual(item.image, live_image)

    @patch("app.providers.services.get_media_metadata")
    def test_media_details_keeps_existing_item_image(self, mock_get_metadata):
        """Item.image is left alone when already set."""
        existing_image = "http://example.com/stored.jpg"
        mock_get_metadata.return_value = {
            "media_id": "238",
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/fresh.jpg",
            "max_progress": 1,
            "overview": "Test overview",
            "release_date": "2023-01-01",
        }

        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image=existing_image,
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                    "title": "test-movie",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        item.refresh_from_db()
        self.assertEqual(item.image, existing_image)

    @patch("app.providers.services.get_media_metadata")
    def test_animeseries_details_includes_seasons(self, mock_get_metadata):
        """Test the AnimeSeries details page shows its season-switcher."""
        mock_get_metadata.return_value = {
            "title": "My Hero Academia",
            "image": "http://example.com/image.jpg",
            "synopsis": "A hero story.",
            "genres": ["Action", "Anime"],
            "media_type": MediaTypes.ANIME_SERIES.value,
            "media_id": "305074",
            "source": Sources.TVDB.value,
            "related": {
                "seasons": [
                    {
                        "source": Sources.TVDB.value,
                        "media_type": MediaTypes.ANIME_SEASON.value,
                        "media_id": "305074",
                        "title": "My Hero Academia",
                        "season_number": 1,
                        "image": "http://example.com/season.jpg",
                        "max_progress": 13,
                    },
                ],
            },
        }

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.ANIME_SERIES.value,
                    "media_id": "305074",
                    "title": "my-hero-academia",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("seasons", response.context["media"]["related"])
        self.assertEqual(len(response.context["media"]["related"]["seasons"]), 1)


class TrackButtonTargetTests(TestCase):
    """The details page's tracker button must target an id used only once."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    @patch("app.providers.services.get_media_metadata")
    def test_target_unique_when_collection_contains_the_movie(self, mock_get_metadata):
        """A movie in its own collection renders a card with a track modal too.

        The hero modal is teleported to the end of <body>, so if both used the
        same id, htmx would swap the form into the card's hidden modal and the
        hero overlay would stay empty.
        """
        mock_get_metadata.return_value = {
            "media_id": "1915",
            "title": "Manta, Manta",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "related": {
                "collection": [
                    {
                        "media_id": "1915",
                        "title": "Manta, Manta",
                        "media_type": MediaTypes.MOVIE.value,
                        "source": Sources.TMDB.value,
                        "image": "http://example.com/image.jpg",
                    },
                ],
            },
        }

        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "1915",
                    "title": "manta-manta",
                },
            ),
        )

        html = response.content.decode()
        match = re.search(
            r'hx-target="#([^"]+)"[^>]*\s+@click="trackOpen = true"',
            html,
        )
        self.assertIsNotNone(match)
        self.assertEqual(html.count(f'id="{match.group(1)}"'), 1)


@patch("app.providers.services.get_media_metadata")
class BackdropHeroTests(TestCase):
    """The details header shows the backdrop, or the blurred poster without one."""

    BACKDROP = "https://image.tmdb.org/t/p/w1280/b.jpg"

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _render(self, mock_get_metadata, **extra):
        mock_get_metadata.return_value = {
            "media_id": "238",
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "synopsis": "Test overview",
            **extra,
        }
        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                    "title": "test-movie",
                },
            ),
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_details_with_backdrop_renders_backdrop_image(self, mock_get_metadata):
        """A backdrop URL renders as the header image instead of the poster blur."""
        html = self._render(mock_get_metadata, backdrop=self.BACKDROP)
        self.assertIn("data-hero-backdrop", html)
        self.assertIn(f'src="{self.BACKDROP}"', html)
        self.assertNotIn("data-hero-fallback", html)

    def test_details_with_empty_backdrop_uses_fallback(self, mock_get_metadata):
        """An empty backdrop falls back to the blurred poster."""
        html = self._render(mock_get_metadata, backdrop="")
        self.assertIn("data-hero-fallback", html)
        self.assertNotIn("data-hero-backdrop", html)

    def test_details_without_backdrop_key_uses_fallback(self, mock_get_metadata):
        """Metadata cached before backdrops existed falls back to the poster blur."""
        html = self._render(mock_get_metadata)
        self.assertIn("data-hero-fallback", html)
        self.assertNotIn("data-hero-backdrop", html)

    def test_backdrop_gradients_use_canvas_token(self, mock_get_metadata):
        """The overlays fade to the theme's canvas colour, never a fixed dark one."""
        html = self._render(mock_get_metadata, backdrop=self.BACKDROP)
        overlays = re.findall(r"<div[^>]*data-hero-overlay[^>]*>", html)
        self.assertEqual(len(overlays), 2)
        for overlay in overlays:
            self.assertIn("from-canvas", overlay)
            self.assertNotRegex(overlay, r"#[0-9a-fA-F]{3,6}|black")

    def test_backdrop_image_is_decorative(self, mock_get_metadata):
        """The backdrop is hidden from assistive tech and loads with high priority."""
        html = self._render(mock_get_metadata, backdrop=self.BACKDROP)
        img = re.search(r"<img[^>]*data-hero-backdrop[^>]*>", html).group(0)
        for attr in (
            'alt=""',
            'aria-hidden="true"',
            'fetchpriority="high"',
            'decoding="async"',
        ):
            self.assertIn(attr, img)

    def test_backdrop_start_fade_is_stronger_below_xl(self, mock_get_metadata):
        """At tablet widths the text spans the header, so the fade stays mostly opaque.

        From xl the capped text column (max-w-2xl) leaves room, so more of the
        image can show.
        """
        html = self._render(mock_get_metadata, backdrop=self.BACKDROP)
        overlays = re.findall(r"<div[^>]*data-hero-overlay[^>]*>", html)
        start_fade = next(o for o in overlays if "bg-linear-to-r" in o)
        self.assertIn("md:to-canvas/70", start_fade)
        self.assertIn("xl:to-canvas/30", start_fade)
