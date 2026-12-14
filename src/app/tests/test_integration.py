import os
from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.browser


class IntegrationTest(StaticLiveServerTestCase):
    """Integration tests for the application."""

    @classmethod
    def setUpClass(cls):
        """Set up the test class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        # use headless=False, slow_mo=200 to see the browser
        cls.browser = cls.playwright.chromium.launch()
        cls.page = cls.browser.new_page()

    def setUp(self):
        """Set up test data for CustomList model."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.page.goto(f"{self.live_server_url}/")
        self.page.get_by_placeholder("Enter your username").fill(
            self.credentials["username"],
        )
        self.page.get_by_placeholder("Enter your password").fill(
            self.credentials["password"],
        )
        self.page.get_by_role("button", name="Sign in").click()

    @classmethod
    def tearDownClass(cls):
        """Tear down the test class."""
        super().tearDownClass()
        cls.browser.close()
        cls.playwright.stop()

    def test_season_progress_edit(self):
        """Test the progress edit of a season."""
        self.page.get_by_placeholder("Search tv shows...").fill("breaking bad")
        self.page.get_by_role("button").nth(1).click()
        expect(self.page.locator("h2")).to_contain_text("Search Results")
        self.page.get_by_title("Breaking Bad", exact=True).click()
        expect(self.page.get_by_role("main")).to_contain_text("Breaking Bad")
        self.page.get_by_title("Season 1").click()
        expect(self.page.get_by_role("main")).to_contain_text("Season 1")
        self.page.locator(".p-2").first.click()
        expect(self.page.get_by_role("main")).to_contain_text("Track Episode")
        self.page.locator(".relative > .px-2").first.click()
        self.page.get_by_role("button", name="Fill in air date").click()
        self.page.get_by_role("button", name="Add watch").click()

        datetime_format = "%Y-%m-%d"

        # Episode 1 air date is 2008-01-20
        fixed_date = date(2008, 1, 20)

        expect(self.page.get_by_role("main")).to_contain_text(
            f"Last watched: {fixed_date.strftime(datetime_format)}",
        )
        self.page.get_by_role("link", name="Home").click()
        expect(
            self.page.locator("#media-grid-in-progress-season").get_by_text(
                "Breaking Bad S1",
            ),
        ).to_be_visible()
        self.page.locator("#media-grid-in-progress-season").get_by_role("button").nth(
            4,
        ).click()
        self.page.locator("#media-grid-in-progress-season").get_by_title(
            "Breaking Bad S1",
        ).click()

        today = timezone.localtime().strftime(datetime_format)
        expect(self.page.get_by_role("main")).to_contain_text(f"Last watched: {today}")

    def test_tv_completed(self):
        """Test the completed status of a TV show."""
        self.page.get_by_placeholder("Search tv shows...").click()
        self.page.get_by_placeholder("Search tv shows...").fill("breaking bad")
        self.page.locator("form").filter(has_text="TV Shows TV").get_by_role(
            "button",
        ).first.click()
        expect(self.page.locator("h2")).to_contain_text("Search Results")
        self.page.get_by_title("Breaking Bad", exact=True).click()
        expect(self.page.get_by_role("main")).to_contain_text("Breaking Bad")
        self.page.locator("button").filter(has_text="Add to tracker").click()
        expect(self.page.locator("#track-details-tv-1396")).to_contain_text("Status")
        self.page.get_by_label("Status").select_option("Completed")
        self.page.get_by_role("button", name="Add", exact=True).click()
        self.page.get_by_role("link", name="TV Shows").click()
        self.page.get_by_role("link", name="Table View").click()
        expect(self.page.locator("tbody")).to_contain_text("62")

    def test_season_completed(self):
        """Test the completed status of a season."""
        self.page.get_by_placeholder("Search tv shows...").fill("breaking bad")
        self.page.get_by_role("button").nth(1).click()
        expect(self.page.locator("h2")).to_contain_text("Search Results")
        self.page.get_by_title("Breaking Bad", exact=True).click()
        expect(self.page.get_by_role("main")).to_contain_text("Breaking Bad")
        self.page.get_by_title("Season 1").click()
        expect(self.page.get_by_role("main")).to_contain_text("Season 1")
        self.page.get_by_role("button", name="Add to tracker").click()
        expect(self.page.locator("#track-details-season-1396-1")).to_contain_text("Status")
        self.page.get_by_role("button", name="Add", exact=True).click()
        self.page.get_by_role("link", name="TV Seasons").click()
        self.page.get_by_role("link", name="Table View").click()
        expect(self.page.locator("tbody")).to_contain_text("Completed")
        expect(self.page.locator("tbody")).to_contain_text("7")

    def test_tv_manual(self):
        """Test the manual creation of a TV show."""
        # Create TV show
        self.page.get_by_role("link", name="Add custom entry").click()
        self.page.get_by_placeholder("Enter title").click()
        self.page.get_by_placeholder("Enter title").fill("Friends")
        self.page.get_by_placeholder("Enter image URL").click()
        self.page.get_by_placeholder("Enter image URL").fill(
            "https://media.themoviedb.org/t/p/w300_and_h450_bestv2/2koX1xLkpTQM4IZebYvKysFW1Nh.jpg",
        )
        self.page.get_by_role("combobox").select_option("In progress")
        self.page.get_by_role("button", name="Create Entry").click()
        expect(self.page.locator("html")).to_contain_text(
            "Friends added successfully.",
        )

        # Create season
        self.page.get_by_role("button", name="Season").click()
        expect(self.page.get_by_role("main")).to_contain_text("Parent TV Show")
        self.page.get_by_placeholder("Search for a TV show...").click()
        self.page.get_by_placeholder("Search for a TV show...").type("fri")
        expect(self.page.locator("#parent-tv-results")).to_contain_text("Friends")
        self.page.get_by_role("button", name="Friends").click()
        self.page.get_by_placeholder("Enter image URL").click()
        self.page.get_by_placeholder("Enter image URL").fill(
            "https://media.themoviedb.org/t/p/w130_and_h195_bestv2/odCW88Cq5hAF0ZFVOkeJmeQv1nV.jpg",
        )
        self.page.get_by_role("button", name="Create Entry").click()
        expect(self.page.locator("body")).to_contain_text(
            "Friends S1 added successfully.",
        )

        # Create episode
        self.page.get_by_role("button", name="Episode").click()
        expect(self.page.get_by_role("main")).to_contain_text("Parent Season")
        self.page.get_by_placeholder("Search for a season...").click()
        self.page.get_by_placeholder("Search for a season...").type("frien")
        expect(self.page.locator("#parent-season-results")).to_contain_text(
            "Friends - Season 1",
        )
        self.page.get_by_role("button", name="Friends - Season").click()
        self.page.get_by_placeholder("Enter image URL").click()
        self.page.get_by_placeholder("Enter image URL").fill(
            "https://media.themoviedb.org/t/p/w227_and_h127_bestv2/v6Elr1W2elOyGi1MClgV0mIBVHC.jpg",
        )
        self.page.locator('input[name="end_date"]').fill("2025-03-07")
        self.page.get_by_role("button", name="Create Entry").click()
        expect(self.page.locator("body")).to_contain_text(
            "Friends S1E1 added successfully.",
        )

        # Check visibility
        self.page.get_by_role("link", name="TV Shows").click()
        self.page.get_by_role("link", name="Grid View").click()
        expect(self.page.get_by_role("main")).to_contain_text("Friends")
        self.page.get_by_role("link", name="TV Seasons").click()
        self.page.get_by_role("link", name="Grid View").click()
        expect(self.page.get_by_role("main")).to_contain_text("Friends S1")
        self.page.get_by_role("link", name="TV Shows").click()
        self.page.get_by_title("Friends").click()
        expect(self.page.get_by_role("main")).to_contain_text("Friends")
        expect(self.page.get_by_role("main")).to_contain_text("Season 1")
        self.page.get_by_title("Season 1").click()
        expect(self.page.get_by_role("main")).to_contain_text("Season 1")
        expect(self.page.get_by_role("main")).to_contain_text(
            "Episode 1 • Unknown air date",
        )

    def test_obfuscate_unseen_episodes_enabled(self):
        """Test that obfuscate_unseen_episodes setting is accessible and functional."""
        # Navigate to preferences
        self.page.get_by_role("link", name="Settings").click()
        self.page.get_by_role("link", name="Preferences").click()

        # Verify the obfuscate setting is visible
        expect(self.page.get_by_role("main")).to_contain_text(
            "Obfuscate Unseen Episodes"
        )
        expect(self.page.get_by_role("main")).to_contain_text(
            "unseen episode images and descriptions will be blurred"
        )

        # Find and check the obfuscate checkbox by clicking the label
        # The checkbox is sr-only (hidden), so we need to click the label
        obfuscate_label = self.page.locator(
            'label:has(input[name="obfuscate_unseen_episodes"])'
        )
        obfuscate_label.click()

        # Save preferences
        self.page.get_by_role("button", name="Save Preferences").click()

        # Verify success message
        expect(self.page.locator("html")).to_contain_text("Settings updated")

        # Verify setting persisted
        self.page.get_by_role("link", name="Preferences").click()
        obfuscate_checkbox = self.page.locator(
            'input[name="obfuscate_unseen_episodes"]'
        )
        expect(obfuscate_checkbox).to_be_checked()

    def test_obfuscate_unseen_episodes_disabled(self):
        """Test toggling obfuscate_unseen_episodes setting off."""
        # Navigate to preferences
        self.page.get_by_role("link", name="Settings").click()
        self.page.get_by_role("link", name="Preferences").click()

        # Find the obfuscate checkbox
        obfuscate_checkbox = self.page.locator(
            'input[name="obfuscate_unseen_episodes"]'
        )
        if obfuscate_checkbox.is_checked():
            # Click the label to uncheck (checkbox is sr-only, so click label)
            obfuscate_label = self.page.locator(
                'label:has(input[name="obfuscate_unseen_episodes"])'
            )
            obfuscate_label.click()

            # Save preferences
            self.page.get_by_role("button", name="Save Preferences").click()

            # Verify success message
            expect(self.page.locator("html")).to_contain_text("Settings updated")

            # Verify setting persisted as unchecked
            self.page.get_by_role("link", name="Preferences").click()
            obfuscate_checkbox = self.page.locator(
                'input[name="obfuscate_unseen_episodes"]'
            )
            expect(obfuscate_checkbox).not_to_be_checked()


class PullToRefreshTest(StaticLiveServerTestCase):
    """Integration tests for the standalone-PWA pull-to-refresh gesture.

    Uses its own browser/page (rather than IntegrationTest's shared one)
    because it needs to override window.matchMedia to emulate standalone
    display mode, which would otherwise leak into unrelated tests sharing
    the same page.
    """

    @classmethod
    def setUpClass(cls):
        """Set up the test class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        """Tear down the test class."""
        super().tearDownClass()
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        """Create a user to log in as."""
        self.credentials = {"username": "test", "password": "12345"}
        get_user_model().objects.create_user(**self.credentials)

    def _open_page(self, *, standalone):
        """Open a logged-in, phone-viewport page, emulating standalone mode or not."""
        matches_expr = "query.includes('standalone')" if standalone else "false"
        page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.addCleanup(page.close)
        page.add_init_script(
            "window.matchMedia = (query) => ({"
            f" matches: {matches_expr},"
            " addListener: () => {}, removeListener: () => {} });",
        )
        page.goto(self.live_server_url)
        username, password = self.credentials["username"], self.credentials["password"]
        page.get_by_placeholder("Enter your username").fill(username)
        page.get_by_placeholder("Enter your password").fill(password)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_load_state("networkidle")
        page.evaluate("window.__pullToRefreshTestMarker = 'still-here'")
        return page

    def _dispatch_touch(self, page, event_type, client_y):
        page.evaluate(
            """([type, clientY]) => {
                const touch = new Touch({
                    identifier: 1, target: document.body, clientX: 195, clientY,
                });
                const event = new TouchEvent(type, {
                    touches: type === 'touchend' ? [] : [touch],
                    changedTouches: [touch],
                    bubbles: true, cancelable: true,
                });
                document.dispatchEvent(event);
            }""",
            [event_type, client_y],
        )

    def _swipe_down(self, page, distance):
        self._dispatch_touch(page, "touchstart", 100)
        self._dispatch_touch(page, "touchmove", 100 + distance)
        self._dispatch_touch(page, "touchend", 100 + distance)

    def test_pull_below_threshold_does_not_reload(self):
        """A short downward swipe resets without reloading the page."""
        page = self._open_page(standalone=True)

        self._swipe_down(page, 30)
        page.wait_for_timeout(100)

        expect(page.locator("#pull-refresh-indicator")).to_have_js_property(
            "style.transform",
            "",
        )
        marker = page.evaluate("window.__pullToRefreshTestMarker")
        self.assertEqual(marker, "still-here")

    def test_pull_past_threshold_reloads(self):
        """A long downward swipe past the threshold reloads the page."""
        page = self._open_page(standalone=True)

        with page.expect_navigation():
            self._swipe_down(page, 120)
        page.wait_for_load_state("networkidle")

        self.assertIsNone(page.evaluate("window.__pullToRefreshTestMarker"))

    def test_gesture_is_ignored_outside_standalone_mode(self):
        """Outside standalone PWA mode, the gesture listeners are never attached."""
        page = self._open_page(standalone=False)

        self._swipe_down(page, 120)
        page.wait_for_timeout(100)

        marker = page.evaluate("window.__pullToRefreshTestMarker")
        self.assertEqual(marker, "still-here")

    def test_touchcancel_resets_without_reloading(self):
        """An OS-interrupted gesture (touchcancel) resets instead of getting stuck."""
        page = self._open_page(standalone=True)

        self._dispatch_touch(page, "touchstart", 100)
        self._dispatch_touch(page, "touchmove", 220)
        page.evaluate(
            "document.dispatchEvent(new Event('touchcancel', { bubbles: true }))",
        )
        page.wait_for_timeout(100)

        expect(page.locator("#pull-refresh-indicator")).to_have_js_property(
            "style.transform",
            "",
        )
        marker = page.evaluate("window.__pullToRefreshTestMarker")
        self.assertEqual(marker, "still-here")

    def test_second_touch_cancels_the_gesture(self):
        """A second finger landing mid-gesture cancels it instead of reloading."""
        page = self._open_page(standalone=True)

        self._dispatch_touch(page, "touchstart", 100)
        page.evaluate(
            """() => {
                const target = document.body;
                const touchA = new Touch({
                    identifier: 1, target, clientX: 195, clientY: 150,
                });
                const touchB = new Touch({
                    identifier: 2, target, clientX: 100, clientY: 150,
                });
                document.dispatchEvent(new TouchEvent('touchmove', {
                    touches: [touchA, touchB], changedTouches: [touchB],
                    bubbles: true, cancelable: true,
                }));
            }""",
        )
        self._dispatch_touch(page, "touchend", 220)
        page.wait_for_timeout(100)

        marker = page.evaluate("window.__pullToRefreshTestMarker")
        self.assertEqual(marker, "still-here")
