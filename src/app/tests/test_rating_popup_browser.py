"""Browser test: the "Your score" popup stays on screen on a phone."""

import os
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import sync_playwright

from app.models import Item, MediaTypes, Movie, Sources, Status

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}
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
        """Create a tracked movie and log in on a phone-sized page."""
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
        context = self.browser.new_context(viewport=PHONE)
        self.addCleanup(context.close)
        context.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": self.client.cookies["sessionid"].value,
                    "url": self.live_server_url,
                },
            ],
        )
        self.page = context.new_page()

    def test_popup_fits_phone_viewport(self):
        """All ten stars sit inside the viewport when the popup opens."""
        self.page.goto(
            f"{self.live_server_url}/details/tmdb/movie/602/independence-day",
        )
        self.page.get_by_text("Click to edit").click()

        star_ten = self.page.locator("button[hx-vals*='\"score\": 10 ']")
        star_ten.wait_for(state="visible")
        box = star_ten.bounding_box()

        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], PHONE["width"])
