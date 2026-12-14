"""Browser test: the "Your score" popup is fully visible and tappable."""

import os
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import sync_playwright

from app.models import Item, MediaTypes, Movie, Sources, Status

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1440, "height": 900}
METADATA = {
    "media_id": "602",
    "title": "Independence Day",
    "media_type": MediaTypes.MOVIE.value,
    "source": Sources.TMDB.value,
    "image": "http://example.com/image.jpg",
    "overview": "Aliens.",
    "release_date": "1996-07-02",
    "score": 6.9,
    "score_count": 11001,
    "backdrop": "http://example.com/backdrop.jpg",
}


class RatingPopupBrowserTest(StaticLiveServerTestCase):
    """The rating popup must fit the viewport so every star is tappable."""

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
        """Create a tracked movie and a logged-in browser context."""
        user = get_user_model().objects.create_user(username="test")
        item = Item.objects.create(
            media_id="602",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Independence Day",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=item,
            user=user,
            status=Status.PLANNING.value,
            score=8,
        )
        patcher = patch(
            "app.providers.services.get_media_metadata",
            return_value=METADATA,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.client.force_login(user)
        self.session_cookie = {
            "name": "sessionid",
            "value": self.client.cookies["sessionid"].value,
            "url": self.live_server_url,
        }

    def open_details(self, viewport):
        """Open the movie's details page at the given viewport size."""
        context = self.browser.new_context(viewport=viewport)
        self.addCleanup(context.close)
        context.add_cookies([self.session_cookie])
        page = context.new_page()
        page.goto(
            f"{self.live_server_url}/details/tmdb/movie/602/independence-day",
        )
        return page

    def assert_popup_fully_visible(self, page, viewport):
        """Assert the whole rating popup is on screen and not clipped.

        bounding_box() ignores overflow clipping, so compare the popup panel
        with every ancestor that clips its overflow (the hero section is
        overflow-hidden for its full-bleed backdrop).
        """
        page.get_by_text("Click to edit").click()
        star_ten = page.locator("button[hx-vals*='\"score\": 10 ']")
        star_ten.scroll_into_view_if_needed()
        panel = star_ten.locator("xpath=../..")
        box = panel.bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], viewport["width"])
        clipped_by = panel.evaluate(
            """(panel) => {
                const p = panel.getBoundingClientRect();
                for (let el = panel.parentElement; el; el = el.parentElement) {
                    if (getComputedStyle(el).overflow === "visible") continue;
                    const c = el.getBoundingClientRect();
                    if (p.top < c.top || p.bottom > c.bottom
                        || p.left < c.left || p.right > c.right) {
                        return el.tagName + "." + el.className;
                    }
                }
                return null;
            }""",
        )
        self.assertIsNone(clipped_by, f"rating popup clipped by {clipped_by}")

    def test_popup_fully_visible_on_phone(self):
        """All ten stars can be tapped on a phone."""
        self.assert_popup_fully_visible(self.open_details(PHONE), PHONE)

    def test_popup_fully_visible_on_desktop(self):
        """All ten stars can be clicked on desktop."""
        self.assert_popup_fully_visible(self.open_details(DESKTOP), DESKTOP)

    def test_template_comment_not_rendered(self):
        """Template comments in the score row must not leak into the page."""
        page = self.open_details(PHONE)
        self.assertNotIn("{#", page.inner_text("body"))
