"""Integration tests for the light/dark/system theme switcher.

Uses its own browser/page (rather than IntegrationTest's shared one)
because several tests need to clear localStorage between cases, which
would leak state into unrelated tests sharing the same page.
"""

import os

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.browser


class ThemeSwitcherTest(StaticLiveServerTestCase):
    """Integration tests for the theme switcher control and persistence."""

    @classmethod
    def setUpClass(cls):
        """Start Playwright and launch a shared browser for the class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        """Close the shared browser and stop Playwright."""
        super().tearDownClass()
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        """Log in and open Preferences settings for each test."""
        self.credentials = {"username": "test", "password": "12345"}
        get_user_model().objects.create_user(**self.credentials)
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.goto(f"{self.live_server_url}/")
        self.page.get_by_placeholder("Enter your username").fill(
            self.credentials["username"],
        )
        self.page.get_by_placeholder("Enter your password").fill(
            self.credentials["password"],
        )
        self.page.get_by_role("button", name="Sign in").click()
        self.page.get_by_role("link", name="Settings").click()
        self.page.get_by_role("link", name="Preferences").click()

    def test_default_theme_has_no_data_theme_attribute(self):
        """Test the OS preference is deferred to, not forced.

        With nothing in localStorage, the app defers to the OS preference
        via CSS media query rather than forcing a theme.
        """
        expect(self.page.locator("html")).not_to_have_attribute("data-theme", "light")
        expect(self.page.locator("html")).not_to_have_attribute("data-theme", "dark")

    def test_clicking_dark_sets_data_theme_and_persists_after_reload(self):
        """Test picking Dark sets data-theme and survives a reload."""
        self.page.get_by_role("button", name="Dark", exact=True).click()
        expect(self.page.locator("html")).to_have_attribute("data-theme", "dark")

        self.page.reload()
        expect(self.page.locator("html")).to_have_attribute("data-theme", "dark")

    def test_clicking_light_sets_data_theme_and_persists_after_reload(self):
        """Test picking Light sets data-theme and survives a reload."""
        self.page.get_by_role("button", name="Light", exact=True).click()
        expect(self.page.locator("html")).to_have_attribute("data-theme", "light")

        self.page.reload()
        expect(self.page.locator("html")).to_have_attribute("data-theme", "light")

    def test_clicking_system_after_dark_removes_data_theme(self):
        """Test switching back to System removes the forced data-theme."""
        self.page.get_by_role("button", name="Dark", exact=True).click()
        expect(self.page.locator("html")).to_have_attribute("data-theme", "dark")

        self.page.get_by_role("button", name="System", exact=True).click()
        expect(self.page.locator("html")).not_to_have_attribute("data-theme", "dark")

    def test_system_preference_change_updates_meta_theme_color_live(self):
        """Test the live matchMedia listener updates theme-color.

        While pref is 'system', an OS-level theme flip (emulated here
        via Playwright) must update <meta name="theme-color"> without a
        page reload - this is the live matchMedia listener.
        """
        self.page.get_by_role("button", name="System", exact=True).click()

        self.page.emulate_media(color_scheme="light")
        self.page.wait_for_timeout(50)
        light_color = self.page.locator('meta[name="theme-color"]').get_attribute(
            "content",
        )

        self.page.emulate_media(color_scheme="dark")
        self.page.wait_for_timeout(50)
        dark_color = self.page.locator('meta[name="theme-color"]').get_attribute(
            "content",
        )

        assert light_color != dark_color  # noqa: S101
