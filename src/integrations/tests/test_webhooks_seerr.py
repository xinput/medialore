import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import TV, Anime, Item, Movie, Sources, Status


@override_settings(
    SEERR_WEBHOOK_SECRET="test-secret",  # noqa: S106
    SEERR_TARGET_USERNAME="testuser",
)
class SeerrWebhookTests(TestCase):
    """Tests for the Seerr webhook."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="testuser",
            password="12345",  # noqa: S106
        )
        self.url = reverse("seerr_webhook")

    def _post(self, payload, secret="test-secret"):  # noqa: S107
        return self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            headers={"Authorization": secret} if secret is not None else {},
        )

    def test_invalid_secret(self):
        """Test an incorrect Authorization header returns 401."""
        response = self._post(
            {"notification_type": "MEDIA_APPROVED"},
            secret="wrong-secret",  # noqa: S106
        )
        self.assertEqual(response.status_code, 401)

    def test_missing_secret(self):
        """Test a missing Authorization header returns 401."""
        response = self._post({"notification_type": "MEDIA_APPROVED"}, secret=None)
        self.assertEqual(response.status_code, 401)

    @override_settings(SEERR_TARGET_USERNAME="does-not-exist")
    def test_unknown_target_username(self):
        """Test a misconfigured SEERR_TARGET_USERNAME returns 500."""
        response = self._post({"notification_type": "MEDIA_APPROVED"})
        self.assertEqual(response.status_code, 500)

    def test_ignores_non_approved_notification(self):
        """Test a pending (not yet approved) request is ignored."""
        response = self._post(
            {
                "notification_type": "MEDIA_PENDING",
                "media_type": "movie",
                "tmdb_id": "603",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Movie.objects.exists())

    @patch("app.providers.services.get_media_metadata")
    def test_approved_movie_creates_planning_entry(self, mock_get_metadata):
        """Test an approved movie request is added as Planning."""
        mock_get_metadata.return_value = {
            "title": "The Matrix",
            "title_en": "The Matrix",
            "image": "http://example.com/matrix.jpg",
        }

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "movie",
                "tmdb_id": "603",
            },
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.PLANNING.value)
        self.assertEqual(movie.item.source, Sources.TMDB.value)

    @patch("app.providers.services.get_media_metadata")
    def test_autoapproved_tv_creates_planning_entry(self, mock_get_metadata):
        """Test an auto-approved TV request is added as Planning."""
        mock_get_metadata.return_value = {
            "title": "Breaking Bad",
            "title_en": "Breaking Bad",
            "image": "http://example.com/bb.jpg",
        }

        response = self._post(
            {
                "notification_type": "MEDIA_AUTO_APPROVED",
                "media_type": "tv",
                "tmdb_id": "1396",
            },
        )

        self.assertEqual(response.status_code, 200)
        tv = TV.objects.get(item__media_id="1396", user=self.user)
        self.assertEqual(tv.status, Status.PLANNING.value)

    @patch("app.providers.anime_mappings.get_mal_id_from_tmdb_movie")
    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_approved_anime_movie_goes_to_anime_model(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
        mock_get_mal_id,
    ):
        """Test a movie request with a MAL mapping is added as Anime, not Movie."""
        mock_get_metadata.return_value = {
            "title": "Perfect Blue",
            "title_en": "Perfect Blue",
            "image": "http://example.com/pb.jpg",
        }
        mock_fetch_mapping.return_value = {}
        mock_get_mal_id.return_value = (437, "437")

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "movie",
                "tmdb_id": "10494",
            },
        )

        self.assertEqual(response.status_code, 200)
        anime = Anime.objects.get(item__media_id="10494", user=self.user)
        self.assertEqual(anime.status, Status.PLANNING.value)
        self.assertFalse(Movie.objects.exists())

    @patch("app.providers.services.get_media_metadata")
    def test_already_tracked_movie_not_duplicated(self, mock_get_metadata):
        """Test an already-tracked movie isn't duplicated on request approval."""
        mock_get_metadata.return_value = {
            "title": "The Matrix",
            "title_en": "The Matrix",
            "image": "http://example.com/matrix.jpg",
            "max_progress": 1,
        }
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type="movie",
            title="The Matrix",
            image="http://example.com/matrix.jpg",
        )
        Movie.objects.create(item=item, user=self.user, status=Status.COMPLETED.value)

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "movie",
                "tmdb_id": "603",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.filter(item=item, user=self.user).count(), 1)
        self.assertEqual(
            Movie.objects.get(item=item, user=self.user).status,
            Status.COMPLETED.value,
        )
