import csv
import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase


class MarqueeToCsvCommandTests(SimpleTestCase):
    """Tests for the marquee_to_csv management command."""

    def test_writes_csv_with_header_and_rows(self):
        """The command writes a header plus one row per converted entry."""
        export_data = {
            "movies": [{"id": "m1", "tmdbId": 603, "title": "The Matrix"}],
            "shows": [],
            "episodes": [],
            "watchHistory": [
                {
                    "id": "wh1",
                    "mediaType": "movie",
                    "mediaId": "m1",
                    "movieId": "m1",
                    "watchedAt": "2026-01-01T20:00:00.000Z",
                    "source": "plex",
                },
            ],
            "watchlist": [],
            "ratings": [],
        }

        with tempfile.TemporaryDirectory() as tmp_dir:
            json_path = Path(tmp_dir) / "export.json"
            csv_path = Path(tmp_dir) / "output.csv"
            json_path.write_text(json.dumps(export_data), encoding="utf-8")

            call_command("marquee_to_csv", str(json_path), str(csv_path))

            with csv_path.open(encoding="utf-8") as csv_file:
                rows = list(csv.DictReader(csv_file))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["media_id"], "603")
        self.assertEqual(rows[0]["media_type"], "movie")
        self.assertEqual(rows[0]["status"], "Completed")

    def test_missing_json_file_raises_command_error(self):
        """A missing input JSON file raises CommandError instead of crashing."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = Path(tmp_dir) / "output.csv"
            with self.assertRaises(CommandError):
                call_command(
                    "marquee_to_csv",
                    str(Path(tmp_dir) / "missing.json"),
                    str(csv_path),
                )
