import csv
import io
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import TV, Episode, Movie, Season
from integrations.imports import yamtrack
from integrations.imports.marquee import CSV_FIELDNAMES, convert_marquee_export


class MarqueeCsvRoundTripTests(TestCase):
    """Verify a converted Marquee export imports cleanly through the native importer.

    Also verify that repeated watches produce multiple rows - this is what
    actually proves the "Show Repeats" / "Watched N times" UI picks up
    rewatches imported this way, not just that the CSV looks plausible.
    """

    def setUp(self):
        """Create the user the import targets."""
        self.user = get_user_model().objects.create_user(
            username="roundtrip",
            password="testpass123",  # noqa: S106
        )

    @patch("app.providers.services.get_media_metadata")
    @patch("integrations.imports.marquee.tmdb.find")
    def test_repeated_watches_produce_multiple_rows(self, mock_find, mock_metadata):
        """Repeated movie and episode watches round-trip to multiple raw rows."""
        mock_find.return_value = {"tv_results": [{"id": 95396}]}
        mock_metadata.return_value = {
            "title": "Mock Title",
            "image": "https://example.com/image.jpg",
            "max_progress": 2,
            "last_episode_season": 1,
        }

        export_data = {
            "movies": [{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            "shows": [{"id": "s1", "tvdbId": 12345, "title": "Severance"}],
            "episodes": [
                {
                    "id": "e1",
                    "showId": "s1",
                    "tvdbId": 901,
                    "season": 1,
                    "episodeNumber": 1,
                },
            ],
            "watchHistory": [
                {
                    "id": "wh1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
                {
                    "id": "wh2",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-02-01T20:00:00.000Z",
                    "source": "plex",
                },
                {
                    "id": "wh3",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-01-05T20:00:00.000Z",
                    "source": "plex",
                },
                {
                    "id": "wh4",
                    "mediaType": "episode",
                    "mediaId": "e1",
                    "episodeId": "e1",
                    "watchedAt": "2026-03-05T20:00:00.000Z",
                    "source": "plex",
                },
            ],
            "watchlist": [],
            "ratings": [],
        }

        rows, warnings = convert_marquee_export(export_data)
        self.assertEqual(warnings, [])

        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
        csv_file = io.BytesIO(buffer.getvalue().encode("utf-8"))

        yamtrack.importer(csv_file, self.user, "new")

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 2)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Season.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            2,
        )
