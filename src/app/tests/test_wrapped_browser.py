"""Browser smoke test: the Wrapped story plays, holds and shares."""

import datetime as dt
import os
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.urls import reverse
from playwright.sync_api import sync_playwright

from app.models import Item, MediaTypes, Movie, Sources, Status

pytestmark = pytest.mark.browser

PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1440, "height": 900}
YEAR = 2025
PAST_YEARS = [2024, 2023, 2022]
HOLD_SECONDS = 8
STATE = "(el) => Alpine.$data(el)"


class WrappedBrowserTest(StaticLiveServerTestCase):
    """The story player works in a real browser."""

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
        """Seed a finished year offline and prepare a logged-in cookie."""
        cache.clear()
        self.addCleanup(cache.clear)
        user = get_user_model().objects.create_user(username="test")
        for n, year in enumerate([YEAR] * 4 + PAST_YEARS):
            item = Item.objects.create(
                media_id=f"m{n}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Movie {n}",
                image="",
            )
            end = dt.datetime(year, 3, 1 + n, 20, tzinfo=dt.UTC)
            movie = Movie(
                user=user,
                item=item,
                status=Status.COMPLETED.value,
                end_date=end,
            )
            movie._history_date = end
            movie.save()
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)

        self.client.force_login(user)
        self.session_cookie = {
            "name": "sessionid",
            "value": self.client.cookies["sessionid"].value,
            "url": self.live_server_url,
        }

    def open_story(self, viewport, color_scheme="dark"):
        """Open the Wrapped page; return the page and its collected errors."""
        context = self.browser.new_context(viewport=viewport, color_scheme=color_scheme)
        self.addCleanup(context.close)
        context.add_cookies([self.session_cookie])
        page = context.new_page()
        errors = []
        page.on(
            "console",
            lambda msg: errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(self.live_server_url + reverse("wrapped_year", args=[YEAR]))
        page.wait_for_selector("section[data-slide][data-active]", state="attached")
        return page, errors

    def state(self, page, key):
        """Return one Alpine state value of the story component."""
        return page.eval_on_selector(".wr-root", f"(el) => Alpine.$data(el).{key}")

    def test_light_theme_stays_dark_edge_to_edge(self):
        """In light mode the page behind the story and the bar colour stay dark."""
        page, errors = self.open_story(PHONE, color_scheme="light")

        theme_color = page.eval_on_selector(
            'meta[name="theme-color"]', "(el) => el.content"
        )
        self.assertEqual(theme_color, "#05080B")
        for selector in ("html", "body"):
            background = page.eval_on_selector(
                selector, "(el) => getComputedStyle(el).backgroundColor"
            )
            self.assertEqual(background, "rgb(5, 8, 11)", selector)
        root_z = page.eval_on_selector(
            ".wr-root", "(el) => getComputedStyle(el).zIndex"
        )
        scrim_z = page.eval_on_selector(
            ".statusbar-scrim", "(el) => getComputedStyle(el).zIndex"
        )
        self.assertGreater(int(root_z), int(scrim_z))
        self.assertEqual(errors, [])

    def test_story_tap_hold_and_no_errors(self):
        """Tap advances, hold pauses past one slide duration, no console errors."""
        page, errors = self.open_story(PHONE)
        self.assertGreaterEqual(self.state(page, "count"), 3)
        self.assertEqual(self.state(page, "index"), 0)

        slides = page.locator(".wr-slides")
        box = slides.bounding_box()
        page.mouse.click(box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2)
        self.assertEqual(self.state(page, "index"), 1)
        page.mouse.click(box["x"] + box["width"] * 0.1, box["y"] + box["height"] / 2)
        self.assertEqual(self.state(page, "index"), 0)

        # Hold: no auto-advance for longer than one slide duration (7 s)
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(HOLD_SECONDS * 1000)
        self.assertEqual(self.state(page, "index"), 0)
        self.assertTrue(self.state(page, "held"))
        page.mouse.up()
        page.wait_for_function(
            "Alpine.$data(document.querySelector('.wr-root')).index === 1",
            timeout=9000,
        )

        self.assertEqual(errors, [])

    def test_share_downloads_png(self):
        """The share button downloads the open slide as a PNG on desktop."""
        page, errors = self.open_story(DESKTOP)
        with page.expect_download(timeout=20000) as info:
            page.get_by_label("Share this slide as an image").click()
        self.assertEqual(
            info.value.suggested_filename,
            f"medialore-wrapped-{YEAR}-intro.png",
        )
        self.assertEqual(errors, [])

    def test_share_without_library_notifies(self):
        """Without the screenshot library the share button says so."""
        page, _ = self.open_story(DESKTOP)
        page.evaluate("delete window.modernScreenshot")
        page.get_by_label("Share this slide as an image").click()
        self.assertEqual(self.state(page, "message"), "Couldn't create the image")

    def test_time_machine_slides_load_before_summary(self):
        """Slides arrive after load, before the summary, without moving the viewer."""
        page, errors = self.open_story(PHONE)
        page.wait_for_selector(
            'section[data-slide="time_machine_2022"]',
            state="attached",
        )
        self.assertEqual(
            page.eval_on_selector_all(
                "section[data-slide]",
                "(els) => els.map((el) => el.dataset.slide).slice(-5)",
            ),
            [
                "time_machine_intro",
                "time_machine_2024",
                "time_machine_2023",
                "time_machine_2022",
                "summary",
            ],
        )
        self.assertEqual(
            self.state(page, "count"),
            page.locator("section[data-slide]").count(),
        )
        self.assertEqual(errors, [])

    def test_slides_arriving_keep_current_slide(self):
        """Being on slide 2 when the slides are inserted keeps slide 2 open."""
        page, _ = self.open_story(PHONE)
        page.evaluate(
            """() => {
              const root = document.querySelector('.wr-root');
              const data = Alpine.$data(root);
              data.goTo(2);
              const before = document.querySelector('[data-active]').dataset.slide;
              const el = document.createElement('section');
              el.className = 'wr-slide';
              el.dataset.slide = 'early';
              el.hidden = true;
              root.querySelector('.wr-slides').prepend(el);
              data.refresh();
              window.__before = before;
            }""",
        )
        self.assertEqual(self.state(page, "index"), 3)
        self.assertEqual(
            page.eval_on_selector("[data-active]", "(el) => el.dataset.slide"),
            page.evaluate("window.__before"),
        )
