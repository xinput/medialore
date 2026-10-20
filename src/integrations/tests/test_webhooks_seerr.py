import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    TV,
    Anime,
    AnimeSeason,
    AnimeSeries,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)


class SeerrWebhookTests(TestCase):
    """Tests for the Seerr webhook."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="testuser",
            password="12345",  # noqa: S106
        )
        self.url = reverse("seerr_webhook", kwargs={"token": self.user.token})

    def _post(self, payload):
        return self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_invalid_token(self):
        """Test an unknown token returns 401."""
        url = reverse("seerr_webhook", kwargs={"token": "invalid-token"})
        response = self.client.post(
            url,
            data=json.dumps({"notification_type": "MEDIA_APPROVED"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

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

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_approved_anime_tv_goes_to_anime_series(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
    ):
        """Test a TV request whose TVDB show AniBridge maps is added as AnimeSeries."""
        mock_get_metadata.return_value = {
            "title": "Akame ga Kill!",
            "image": "http://example.com/akame.jpg",
            "tvdb_id": 280329,
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "http://example.com/s1.jpg"},
                ],
            },
        }
        mock_fetch_mapping.return_value = {"tvdb_show:280329:s1": {"mal:22199": {}}}
        self.user.anime_enabled = True
        self.user.save()

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "tv",
                "tmdb_id": "61374",
            },
        )

        self.assertEqual(response.status_code, 200)
        series = AnimeSeries.objects.get(user=self.user)
        self.assertEqual(series.status, Status.PLANNING.value)
        self.assertEqual(series.item.media_id, "280329")
        self.assertEqual(series.item.source, Sources.TVDB.value)
        self.assertEqual(series.item.media_type, MediaTypes.ANIME_SERIES.value)
        season = AnimeSeason.objects.get(related_series=series)
        self.assertEqual(season.item.season_number, 1)
        self.assertEqual(season.status, Status.PLANNING.value)
        self.assertFalse(TV.objects.exists())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_anime_sequel_tmdb_show_goes_to_its_tvdb_series(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
    ):
        """Test a sequel TMDB lists as its own show lands on the TVDB series.

        TMDB has Cyberpunk: Edgerunners 2 as show 326788, TVDB as season 2 of
        384541, and TMDB's metadata carries no TVDB ID for it.
        """
        mock_get_metadata.return_value = {
            "title": "Cyberpunk: Edgerunners",
            "image": "http://example.com/edgerunners.jpg",
            "related": {
                "seasons": [
                    {"season_number": 2, "image": "http://example.com/s2.jpg"},
                ],
            },
        }
        mock_fetch_mapping.return_value = {
            "tmdb_show:326788:s1": {"tvdb_show:384541:s2": {"1-10": "1-10"}},
        }
        self.user.anime_enabled = True
        self.user.save()

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "tv",
                "tmdb_id": "326788",
            },
        )

        self.assertEqual(response.status_code, 200)
        series = AnimeSeries.objects.get(user=self.user)
        self.assertEqual(series.item.media_id, "384541")
        self.assertEqual(series.item.source, Sources.TVDB.value)
        self.assertFalse(TV.objects.exists())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_tv_with_only_specials_mapped_stays_tv(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
    ):
        """Test a show with only season 0 in AniBridge is not treated as anime."""
        mock_get_metadata.return_value = {
            "title": "Some Show",
            "image": "http://example.com/show.jpg",
            "tvdb_id": 1234,
        }
        mock_fetch_mapping.return_value = {
            "tvdb_show:1234:s0": {"mal:1": {}},
            "tvdb_show:12345:s1": {"mal:2": {}},
        }
        self.user.anime_enabled = True
        self.user.save()

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "tv",
                "tmdb_id": "999",
            },
        )

        self.assertEqual(response.status_code, 200)
        tv = TV.objects.get(item__media_id="999", user=self.user)
        self.assertEqual(tv.status, Status.PLANNING.value)
        self.assertFalse(AnimeSeries.objects.exists())

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    @patch("app.providers.services.get_media_metadata")
    def test_anime_tv_stays_tv_when_anime_disabled(
        self,
        mock_get_metadata,
        mock_fetch_mapping,
    ):
        """Test anime detection is skipped for users with anime disabled."""
        mock_get_metadata.return_value = {
            "title": "Akame ga Kill!",
            "image": "http://example.com/akame.jpg",
            "tvdb_id": 280329,
        }
        self.user.anime_enabled = False
        self.user.save()

        response = self._post(
            {
                "notification_type": "MEDIA_APPROVED",
                "media_type": "tv",
                "tmdb_id": "61374",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(TV.objects.filter(item__media_id="61374").exists())
        self.assertFalse(AnimeSeries.objects.exists())
        mock_fetch_mapping.assert_not_called()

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
