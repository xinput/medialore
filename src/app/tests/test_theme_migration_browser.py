"""Browser checks for the Almanac -> Medialore theme key migration.

Runs on the login page: it extends base.html, so the pre-paint theme
script runs there too, and it avoids the live-server login step.
"""

import os

import pytest
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.browser

THROWING_STORAGE = """
for (const name of ['getItem', 'setItem', 'removeItem']) {
  Storage.prototype[name] = function () { throw new Error('storage blocked'); };
}
"""


class ThemeMigrationTest(StaticLiveServerTestCase):
    """The stored theme survives the rename, and blocked storage is harmless."""

    @classmethod
    def setUpClass(cls):
        """Start Playwright and launch a browser for the class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        """Close the browser and stop Playwright."""
        super().tearDownClass()
        cls.browser.close()
        cls.playwright.stop()

    def _page(self, init_script):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        context.add_init_script(init_script)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        return page, errors

    def test_legacy_theme_key_migrates(self):
        """Test almanac-theme moves to medialore-theme and still applies."""
        page, errors = self._page(
            "if (!sessionStorage.getItem('seeded')) {"
            " localStorage.setItem('almanac-theme', 'light');"
            " sessionStorage.setItem('seeded', '1'); }"
        )
        page.goto(f"{self.live_server_url}{reverse('account_login')}")
        assert page.evaluate("document.documentElement.dataset.theme") == "light"  # noqa: S101
        assert page.evaluate("localStorage.getItem('medialore-theme')") == "light"  # noqa: S101
        assert page.evaluate("localStorage.getItem('almanac-theme')") is None  # noqa: S101
        assert errors == []  # noqa: S101

    def test_theme_survives_throwing_storage(self):
        """Test the page renders in system theme when storage throws."""
        page, errors = self._page(THROWING_STORAGE)
        page.goto(f"{self.live_server_url}{reverse('account_login')}")
        assert page.evaluate("document.documentElement.dataset.theme") is None  # noqa: S101
        assert errors == []  # noqa: S101
