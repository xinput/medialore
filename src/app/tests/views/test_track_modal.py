from unittest.mock import patch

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


class TrackModalViewTests(TestCase):
    """Test the track modal view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/image.jpg",
        )
        self.movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )

    def test_track_modal_view_existing_media(self):
        """Test the track modal view for existing media."""
        response = self.client.get(
            reverse(
                "track_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                },
            )
            + "?return_url=/home",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/fill_track.html")

        self.assertIn("form", response.context)
        self.assertIn("media", response.context)
        self.assertEqual(response.context["media"], self.movie)
        self.assertEqual(response.context["return_url"], "/home")
        self.assertIsNone(response.context["release_date"])

    @patch("app.providers.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_track_modal_view_new_media(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
        mock_get_mal_id,
    ):
        """Test the track modal view for new media."""
        mock_get_metadata.return_value = {
            "media_id": "278",
            "title": "New Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "max_progress": 1,
            "details": {"release_date": "2024-01-01"},
        }
        mock_fetch_mapping.return_value = {}
        mock_get_mal_id.return_value = (None, None)

        response = self.client.get(
            reverse(
                "track_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "278",
                },
            )
            + "?return_url=/home&title=New+Movie",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/fill_track.html")

        self.assertIn("form", response.context)
        self.assertEqual(response.context["form"].initial["media_id"], "278")
        self.assertEqual(
            response.context["form"].initial["media_type"],
            MediaTypes.MOVIE.value,
        )
        self.assertEqual(response.context["release_date"], "2024-01-01")

    @patch("app.providers.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_track_modal_new_movie_with_mal_mapping_renders_as_anime(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
        mock_get_mal_id,
    ):
        """A fresh TMDB movie track with a MAL mapping should render as Anime.

        Manually tracking a search result never went through the anime check
        webhooks/imports already do at write time, so it could get stuck as
        a plain Movie - the modal should detect it up front instead.
        """
        mock_fetch_mapping.return_value = {}
        mock_get_mal_id.return_value = (437, "437")
        mock_get_metadata.return_value = {
            "media_id": "10494",
            "title": "Perfect Blue",
            "media_type": MediaTypes.ANIME.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "max_progress": 1,
        }

        response = self.client.get(
            reverse(
                "track_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "10494",
                },
            )
            + "?return_url=/home",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].initial["media_type"],
            MediaTypes.ANIME.value,
        )
        mock_get_mal_id.assert_called_once_with({}, "10494")

    @patch("app.providers.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_track_modal_existing_movie_not_reclassified(
        self,
        mock_fetch_mapping,
        mock_get_mal_id,
    ):
        """An already-tracked Movie row is left alone even with a MAL mapping.

        Reclassifying it here would orphan the existing row instead of
        editing it - that's what migrate_anime_movies is for.
        """
        response = self.client.get(
            reverse(
                "track_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                },
            )
            + "?return_url=/home",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].initial["media_type"],
            MediaTypes.MOVIE.value,
        )
        mock_fetch_mapping.assert_not_called()
        mock_get_mal_id.assert_not_called()

    @patch("app.providers.services.get_media_metadata")
    def test_track_modal_new_season_titles_include_season_number(
        self,
        mock_get_metadata,
    ):
        """TV and anime seasons both show their season number in the title."""
        mock_get_metadata.return_value = {
            "title": "Mushoku Tensei",
            "image": "http://example.com/image.jpg",
            "max_progress": 12,
            "details": {},
        }

        for source, media_type in (
            (Sources.TMDB.value, MediaTypes.SEASON.value),
            (Sources.TVDB.value, MediaTypes.ANIME_SEASON.value),
        ):
            with self.subTest(media_type=media_type):
                response = self.client.get(
                    reverse(
                        "track_modal",
                        kwargs={
                            "source": source,
                            "media_type": media_type,
                            "media_id": "371310",
                            "season_number": 3,
                        },
                    )
                    + "?return_url=/home",
                )

                self.assertEqual(response.context["title"], "Mushoku Tensei S3")
