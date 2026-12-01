from django.test import TestCase

from app.providers import igdb

URL = "https://images.igdb.com/igdb/image/upload/t_1080p/{}.jpg"


class BackdropTests(TestCase):
    """Test choosing a game's backdrop from artworks or screenshots."""

    def test_get_backdrop_url_prefers_artwork(self):
        """Test the first artwork wins over screenshots."""
        response = {
            "artworks": [{"image_id": "ar1"}],
            "screenshots": [{"image_id": "sc1"}],
        }
        self.assertEqual(igdb.get_backdrop_url(response), URL.format("ar1"))

    def test_get_backdrop_url_empty_artworks_uses_screenshot(self):
        """Test an empty artworks list falls through to the first screenshot."""
        response = {"artworks": [], "screenshots": [{"image_id": "sc1"}]}
        self.assertEqual(igdb.get_backdrop_url(response), URL.format("sc1"))

    def test_get_backdrop_url_empty_when_none(self):
        """Test a game without artworks or screenshots has an empty backdrop."""
        self.assertEqual(igdb.get_backdrop_url({}), "")
