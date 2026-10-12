"""The product is called Medialore everywhere users can see it."""

import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.concerts import geo
from app.providers import openlibrary
from events import vapid

SRC = Path(__file__).resolve().parents[2]
TEMPLATES = SRC / "templates"
MANIFEST = SRC / "static" / "favicon" / "site.webmanifest"


def test_manifest_names():
    """Test the PWA manifest names Medialore and keeps its identity."""
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["name"] == "Medialore - Media Tracker"  # noqa: S101
    assert manifest["short_name"] == "Medialore"  # noqa: S101
    assert manifest["id"] == "/"  # noqa: S101
    assert manifest["start_url"] == "/"  # noqa: S101


def test_notification_titles():
    """Test both push notification titles carry the new name."""
    source = (SRC / "events" / "notifications.py").read_text()
    assert 'title="🔔 Medialore: New Releases Available! 🔔"' in source  # noqa: S101
    assert "title = \"📆 Medialore: Today's Releases 📆\"" in source  # noqa: S101
    assert "Almanac" not in source  # noqa: S101


def test_no_almanac_in_templates():
    """Test no template or inline SVG shows the old name."""
    offenders = [
        str(path.relative_to(TEMPLATES))
        for pattern in ("*.html", "*.svg")
        for path in TEMPLATES.rglob(pattern)
        if re.search(r"Almanac(?!Theme)", path.read_text())
    ]
    assert offenders == []  # noqa: S101


def test_no_almanac_in_user_strings():
    """Test outgoing identifiers name Medialore."""
    assert openlibrary.headers["User-Agent"].startswith("Medialore/")  # noqa: S101
    assert geo.USER_AGENT.startswith("Medialore")  # noqa: S101
    assert "mailto:medialore@localhost" in (SRC / "events" / "vapid.py").read_text()  # noqa: S101
    assert vapid  # noqa: S101


class CsvExportFilenameTest(TestCase):
    """CSV exports are named after the app."""

    def test_csv_export_filename(self):
        """Test the download is called medialore_<timestamp>.csv."""
        user = get_user_model().objects.create_user(username="csv", password="pw-12345")  # noqa: S106
        self.client.force_login(user)
        response = self.client.get(reverse("export_csv"))
        assert response["Content-Disposition"].startswith(  # noqa: S101
            'attachment; filename="medialore_'
        )


def test_theme_api_renamed():
    """Test the theme API is window.MedialoreTheme everywhere."""
    for root in (TEMPLATES, SRC / "static" / "js"):
        for path in [*root.rglob("*.html"), *root.rglob("*.js")]:
            assert "AlmanacTheme" not in path.read_text(), path  # noqa: S101
    preferences = (TEMPLATES / "users" / "preferences.html").read_text()
    assert "window.MedialoreTheme" in preferences  # noqa: S101


def test_service_worker_cache_name():
    """Test the service worker cache is renamed (old caches get deleted)."""
    source = (SRC / "static" / "js" / "serviceworker.js").read_text()
    assert "const CACHE_NAME = 'medialore-v1';" in source  # noqa: S101
