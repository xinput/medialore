import json
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse


class ServiceWorkerTests(TestCase):
    """Tests for the service worker and stale-registration cleanup routes."""

    def setUp(self):
        """Set up test client."""
        self.client = Client()

    def test_base_template_registers_service_worker_at_root_scope(self):
        """Test pages register the service worker at a URL the dedicated view serves.

        Registering from a /static/ path means the browser scopes the
        worker to /static/js/ by default (no Service-Worker-Allowed header
        from a plain static-file response), so it never controls any real
        app page - navigator.serviceWorker.ready then hangs forever on
        every page, which is what made the push-notification subscribe/
        unsubscribe buttons silently do nothing.
        """
        credentials = {"username": "test", "password": "12345"}
        get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            f"serviceWorker.register('{reverse('service_worker')}'".encode(),
            response.content,
        )

    def test_service_worker_returns_javascript(self):
        """Test the real service worker file is served with the right headers."""
        response = self.client.get(reverse("service_worker"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/javascript")
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertIn(b"CACHE_NAME", response.content)

    def test_sw_js_serves_a_kill_switch(self):
        """Test /sw.js serves a script that unregisters itself."""
        response = self.client.get("/sw.js")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/javascript")
        self.assertIn(b"unregister", response.content)

    def test_service_worker_does_not_precache_the_home_page(self):
        """Test the precache list never includes '/'.

        The fetch handler is cache-first with no revalidation, so
        precaching '/' meant every normal navigation to Home served the
        snapshot captured at install time forever (only a hard
        reload, which bypasses the service worker, ever saw fresh
        data) - a per-user, constantly-changing page must never be
        precached under a strategy with no invalidation.
        """
        response = self.client.get(reverse("service_worker"))
        content = response.content.decode()

        match = re.search(r"urlsToCache\s*=\s*\[(.*?)\]", content, re.DOTALL)
        precached_urls = [
            url.strip().strip("'\"")
            for url in match.group(1).split(",")
            if url.strip()
        ]

        self.assertNotIn("/", precached_urls)

    def test_workbox_stub_returns_empty_script(self):
        """Test stale workbox-*.js requests get a harmless empty response."""
        response = self.client.get("/workbox-f1770938.js")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/javascript")
        self.assertEqual(response.content, b"")


class InstalledAppTests(TestCase):
    """Tests for the manifest shortcuts, offline page and viewport."""

    def setUp(self):
        """Create and log in a user."""
        self.credentials = {"username": "test", "password": "12345"}
        get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _manifest(self):
        path = Path(settings.STATICFILES_DIRS[0]) / "favicon" / "site.webmanifest"
        return json.loads(path.read_text())

    def test_every_manifest_shortcut_resolves(self):
        """Test each shortcut URL loads a page instead of a 404.

        The media shortcuts used to point at /medialist/<type>, which the
        <username>/<media_type> route read as a user called "medialist".
        """
        for shortcut in self._manifest()["shortcuts"]:
            with self.subTest(url=shortcut["url"]):
                response = self.client.get(shortcut["url"], follow=True)
                self.assertEqual(response.status_code, 200)

    def test_library_route_redirects_to_own_list(self):
        """Test /library/<type> redirects to the signed-in user's list."""
        response = self.client.get("/library/movie")

        self.assertRedirects(
            response,
            reverse("medialist", args=["test", "movie"]),
            fetch_redirect_response=False,
        )

    def test_manifest_does_not_lock_orientation(self):
        """Test the app can rotate on tablets and landscape phones."""
        self.assertNotIn("orientation", self._manifest())

    def test_offline_page_is_public(self):
        """Test the offline page loads without a session, for the precache."""
        self.client.logout()

        response = self.client.get(reverse("offline"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You are offline")

    def test_service_worker_precaches_offline_page(self):
        """Test the offline fallback is in the precache list."""
        response = self.client.get(reverse("service_worker"))

        self.assertIn(f"'{reverse('offline')}'", response.content.decode())

    def test_viewport_allows_zoom(self):
        """Test pinch-to-zoom is not disabled (WCAG 1.4.4)."""
        response = self.client.get(reverse("home"))

        self.assertNotContains(response, "user-scalable=no")
        self.assertNotContains(response, "maximum-scale=1.0")

    def test_manifest_screenshots_exist(self):
        """Test every manifest screenshot points at a real static file."""
        static_root = Path(settings.STATICFILES_DIRS[0])

        for screenshot in self._manifest()["screenshots"]:
            with self.subTest(src=screenshot["src"]):
                relative = screenshot["src"].removeprefix("/static/")
                self.assertTrue((static_root / relative).exists())
