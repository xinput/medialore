import re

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
