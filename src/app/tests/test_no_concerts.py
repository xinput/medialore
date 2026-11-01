"""Pages keep rendering now that concert tracking is gone."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Movie, Sources, Status


class PagesWithoutConcerts(TestCase):
    """Main pages answer 200 for a logged-in user."""

    def setUp(self):
        """Create a user with one movie and log in."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        self.client.force_login(self.user)
        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
        )

    def test_home(self):
        """Home renders."""
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    @patch("app.providers.services.get_media_metadata")
    def test_movie_details(self, mock_get_metadata):
        """A movie detail page renders."""
        mock_get_metadata.return_value = {
            "media_id": "238",
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "source": Sources.TMDB.value,
            "image": "http://example.com/image.jpg",
            "overview": "Test overview",
            "release_date": "2023-01-01",
        }
        url = reverse(
            "media_details",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "media_id": "238",
                "title": "test-movie",
            },
        )
        self.assertEqual(self.client.get(url).status_code, 200)

    @patch("users.views.tmdb.watch_provider_regions", return_value=[])
    def test_settings_pages(self, _regions):
        """Import, export and preferences render."""
        for name in ("import_data", "export_data", "preferences"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_statistics(self):
        """Statistics renders."""
        self.assertEqual(self.client.get(reverse("statistics")).status_code, 200)
