"""Tests for the Wrapped page view."""

import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Item, MediaTypes, Movie, Sources, Status


class WrappedViewTests(TestCase):
    """The /wrapped page."""

    def setUp(self):
        """Create two users, log in the first and empty the cache."""
        cache.clear()
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.other = get_user_model().objects.create_user(
            username="other",
            password="12345",  # noqa: S106
        )
        self.client.login(**self.credentials)
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.addCleanup(cache.clear)

    def _movie(self, user, title, year=2025):
        item = Item.objects.create(
            media_id=title,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
        )
        end = dt.datetime(year, 3, 1, 20, tzinfo=dt.UTC)
        movie = Movie(user=user, item=item, status=Status.COMPLETED.value, end_date=end)
        movie._history_date = end
        movie.save()

    def test_anonymous_redirects_to_login(self):
        """Anonymous users are sent to the login page."""
        self.client.logout()

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_own_data(self):
        """A year with activity renders with year, data and active years."""
        self._movie(self.user, "Mine")

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/wrapped.html")
        self.assertEqual(response.context["year"], 2025)
        self.assertEqual(response.context["data"]["year"], 2025)
        self.assertEqual(response.context["active_years"], [2025])
        self.assertNotContains(response, "Nothing tracked in")

    def test_default_is_current_year(self):
        """/wrapped shows the current year."""
        response = self.client.get(reverse("wrapped"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["year"], timezone.localdate().year)

    def test_empty_year(self):
        """A year without activity shows the empty state."""
        response = self.client.get(reverse("wrapped_year", args=[2026]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing tracked in 2026 yet")

    def test_empty_year_nav_lists_only_other_years(self):
        """The empty state links to other years, never only to itself."""
        with patch(
            "app.views.wrapped.wrapped_cache.active_years",
            return_value=[2026],
        ):
            alone = self.client.get(reverse("wrapped_year", args=[2026]))
        with patch(
            "app.views.wrapped.wrapped_cache.active_years",
            return_value=[2026, 2024],
        ):
            others = self.client.get(reverse("wrapped_year", args=[2026]))

        self.assertNotContains(alone, 'aria-label="Wrapped years"')
        self.assertContains(others, 'aria-label="Wrapped years"')
        self.assertContains(others, f'href="{reverse("wrapped_year", args=[2024])}"')
        self.assertNotContains(
            others,
            f'href="{reverse("wrapped_year", args=[2026])}"',
        )

    def test_other_users_data_never_shown(self):
        """Another user's activity does not leak into this user's page."""
        self._movie(self.other, "Secret Film")

        response = self.client.get(reverse("wrapped_year", args=[2025]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing tracked in 2025 yet")
        self.assertNotContains(response, "Secret Film")
        self.assertEqual(response.context["active_years"], [])
        self.assertEqual(response.context["data"]["by_type"], {})

    def test_future_year_is_404(self):
        """Years after the current one do not exist."""
        response = self.client.get("/wrapped/3000")

        self.assertEqual(response.status_code, 404)

    def test_ancient_year_is_404(self):
        """Years before 1900 do not exist."""
        response = self.client.get("/wrapped/1899")

        self.assertEqual(response.status_code, 404)


SLIDE_ORDER = [
    "intro",
    "first",
    "hours",
    "by_type",
    "genres",
    "show_fact_3",
    "show_fact_2",
    "show_fact_1",
    "top_shows",
    "top_movies",
    "games_books",
    "binge_day",
    "streak",
    "clock",
    "era",
    "top_rated",
    "summary",
]


def _show(title, episodes, fact=None):
    entry = {
        "title": title,
        "image": f"https://example.com/{title}.jpg",
        "episodes": episodes,
        "minutes": episodes * 45,
    }
    if fact is not None:
        entry["fact"] = fact
    return entry


def _full_year(year=2025):
    """Return a Wrapped data dict with every field filled."""
    data = {
        "version": 1,
        "year": year,
        "partial": False,
        "first": {
            "title": "Opening Show",
            "image": "https://example.com/first.jpg",
            "media_type": "episode",
            "local": f"{year}-01-02 21:15",
            "timed": True,
        },
        "hours": {
            "minutes": 1234,
            "watching": 1000,
            "playing": 234,
            "coverage": 0.95,
            "at_least": False,
        },
        "previous_year_minutes": 600,
        "by_type": {"episodes": 40, "shows": 3, "movies": 2, "games": 1},
        "genres": {
            "distinct": 7,
            "top": [{"name": "Drama", "share": 0.5}, {"name": "Comedy", "share": 0.25}],
        },
        "era": {
            "average_year": 2011,
            "decades": [
                {"label": "1990s", "share": 0.25},
                {"label": "2010s", "share": 0.75},
            ],
        },
        "top_shows": [
            _show(
                "Show One",
                20,
                {"kind": "binge", "value": 6, "date": f"{year}-04-05"},
            ),
            _show("Show Two", 12, {"kind": "streak", "value": 5}),
            _show("Show Three", 8, {"kind": "started", "value": 8, "month": 3}),
            _show("Show Four", 5),
        ],
        "top_movies": [
            {
                "title": "Film One",
                "image": "https://example.com/film.jpg",
                "watches": 2,
                "rewatches": 1,
                "score": 9.0,
            },
        ],
        "games_books": {
            "top_game": {
                "title": "Game One",
                "image": "https://example.com/game.jpg",
                "minutes": 234,
            },
            "games": 1,
            "books_finished": 2,
            "pages": 300,
        },
        "binge_day": {"date": f"{year}-04-05", "episodes": 6},
        "streak": {"days": 9},
        "clock": {"hours": [1] * 24, "peak_hour": 21, "late_share": 0.4},
        "top_rated": [
            {
                "title": "Film One",
                "image": "https://example.com/film.jpg",
                "score": 9.0,
                "media_type": "movie",
            },
        ],
    }
    data["summary"] = {
        "minutes": 1234,
        "top_genre": "Drama",
        "top_show": "Show One",
        "top_movie": "Film One",
        "top_game": "Game One",
    }
    return data


class WrappedStoryTests(TestCase):
    """Slides of the Wrapped story, rendered from the year dict."""

    def setUp(self):
        """Log in and serve a crafted year dict instead of building one."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        self.data = _full_year()
        get_year = patch("app.views.wrapped.wrapped_cache.get_year").start()
        get_year.side_effect = lambda _user, _year: self.data
        active = patch("app.views.wrapped.wrapped_cache.active_years").start()
        active.return_value = [2025, 2024]
        self.addCleanup(patch.stopall)

    def _get(self):
        response = self.client.get(reverse("wrapped_year", args=[2025]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_intro_has_no_year_list(self):
        """The intro slide shows the year only, not a list of every year."""
        html = self._get()
        self.assertNotIn('aria-label="Wrapped years"', html)
        self.assertNotIn(f'href="{reverse("wrapped_year", args=[2024])}"', html)

    def test_share_button_and_vendored_script(self):
        """The chrome has a share button and loads modern-screenshot."""
        html = self._get()
        self.assertIn("js/libraries/modern-screenshot-4.7.0.min.js", html)
        self.assertIn('data-year="2025"', html)
        self.assertRegex(
            html,
            r'<button[^>]*type="button"[^>]*aria-label="Share this slide as an image"'
            r'[^>]*@click="share\(\)"',
        )
        self.assertLess(html.index("wr-share"), html.index('class="wr-slides"'))

    def test_every_field_has_a_slide_in_order(self):
        """A full year renders every slide, in the story order."""
        html = self._get()

        positions = [html.find(f'data-slide="{slide}"') for slide in SLIDE_ORDER]

        self.assertNotIn(-1, positions, dict(zip(SLIDE_ORDER, positions, strict=True)))
        self.assertEqual(positions, sorted(positions))
        machine = html.find('id="time-machine"')
        self.assertGreater(machine, positions[SLIDE_ORDER.index("top_rated")])
        self.assertLess(machine, positions[SLIDE_ORDER.index("summary")])

    def test_first_slide_time(self):
        """The first slide shows the time only for a timed activity."""
        html = self._get()
        self.assertRegex(html, r"Your first of 2025, on 2 January at \S+")

        self.data["first"]["timed"] = False
        html = self._get()
        self.assertIn("Your first of 2025, on 2 January.", html)
        self.assertNotRegex(html, r"on 2 January at")

    def test_null_fields_have_no_slide(self):
        """Fields without enough data render no slide."""
        self.data.update(
            {
                "first": None,
                "hours": None,
                "genres": None,
                "era": None,
                "top_movies": [],
                "games_books": None,
                "binge_day": None,
                "streak": None,
                "clock": None,
                "top_rated": [],
            },
        )

        html = self._get()

        for slide in (
            "first",
            "hours",
            "genres",
            "era",
            "top_movies",
            "games_books",
            "binge_day",
            "streak",
            "clock",
            "top_rated",
        ):
            self.assertNotIn(f'data-slide="{slide}"', html, slide)
        self.assertIn('data-slide="intro"', html)
        self.assertIn('data-slide="summary"', html)

    def test_show_facts_count_down(self):
        """Show facts play #3, then #2, then #1."""
        html = self._get()

        third = html.find('data-slide="show_fact_3"')
        second = html.find('data-slide="show_fact_2"')
        first = html.find('data-slide="show_fact_1"')

        self.assertTrue(0 < third < second < first)
        self.assertLess(html.find("Show Three", third), second)

    def test_two_shows_have_two_facts(self):
        """With two shows there is no #3 fact slide."""
        self.data["top_shows"] = self.data["top_shows"][:2]

        html = self._get()

        self.assertNotIn('data-slide="show_fact_3"', html)
        self.assertIn('data-slide="show_fact_2"', html)
        self.assertIn('data-slide="show_fact_1"', html)

    def test_no_shows_no_show_slides(self):
        """Without shows there are no show slides."""
        self.data["top_shows"] = []

        html = self._get()

        self.assertNotIn('data-slide="show_fact', html)
        self.assertNotIn('data-slide="top_shows"', html)

    def test_hours_count_up_target(self):
        """The hours number counts up to whole hours."""
        html = self._get()

        self.assertIn('data-count-to="20"', html)
        self.assertNotIn("at least", html)

    def test_hours_at_least(self):
        """Low runtime coverage says "at least"."""
        self.data["hours"]["at_least"] = True

        html = self._get()

        self.assertIn("at least", html)

    def test_fact_dates_use_month_names(self):
        """Fact dates and months are written out."""
        html = self._get()

        self.assertIn("5 April", html)
        self.assertIn("March", html)

    def test_player_component(self):
        """The story is driven by the wrappedStory component."""
        html = self._get()

        self.assertIn("wrappedStory(", html)
        self.assertIn("js/wrapped.js", html)
        self.assertIn("css/wrapped.css", html)
        self.assertIn(f'href="{reverse("home")}"', html)


class WrappedEntryPointTests(TestCase):
    """Nav item and the Home card."""

    def setUp(self):
        """Log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _home(self, day):
        with patch("django.utils.timezone.localdate", return_value=day):
            response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_nav_links_to_wrapped(self):
        """The navigation has a Wrapped link."""
        html = self._home(dt.date(2026, 3, 10))

        self.assertIn(f'href="{reverse("wrapped")}"', html)

    def test_home_card_in_december(self):
        """In December Home offers this year's Wrapped."""
        html = self._home(dt.date(2026, 12, 10))

        self.assertIn("data-wrapped-card", html)
        self.assertIn(f'href="{reverse("wrapped_year", args=[2026])}"', html)

    def test_home_card_in_january(self):
        """In January Home offers last year's Wrapped."""
        html = self._home(dt.date(2027, 1, 10))

        self.assertIn("data-wrapped-card", html)
        self.assertIn(f'href="{reverse("wrapped_year", args=[2026])}"', html)

    def test_no_home_card_in_march(self):
        """Outside December and January there is no card."""
        html = self._home(dt.date(2026, 3, 10))

        self.assertNotIn("data-wrapped-card", html)


class WrappedTimeMachineViewTests(TestCase):
    """The /wrapped/<year>/time-machine partial."""

    def setUp(self):
        """Create two users, log in the first and empty the cache."""
        cache.clear()
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.other = get_user_model().objects.create_user(
            username="other",
            password="12345",  # noqa: S106
        )
        self.client.login(**self.credentials)
        metadata = patch("app.providers.services.get_media_metadata").start()
        metadata.return_value = {"max_progress": None}
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.addCleanup(cache.clear)
        self.url = reverse("wrapped_time_machine", args=[2025])

    def _movie(self, user, title, year, runtime=None):
        item = Item.objects.create(
            media_id=title,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
            runtime_minutes=runtime,
        )
        end = dt.datetime(year, 3, 1, 20, tzinfo=dt.UTC)
        movie = Movie(user=user, item=item, status=Status.COMPLETED.value, end_date=end)
        movie._history_date = end
        movie.save()

    def test_url(self):
        """The path has no trailing slash."""
        self.assertEqual(self.url, "/wrapped/2025/time-machine")

    def test_anonymous_redirects_to_login(self):
        """Anonymous users are sent to the login page."""
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_post_not_allowed(self):
        """Only GET is allowed."""
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_slides_for_own_earlier_years_only(self):
        """Own earlier years render slides; another user's years do not."""
        self._movie(self.user, "Mine 2023", 2023)
        self._movie(self.other, "Theirs 2022", 2022)
        self._movie(self.user, "Story year", 2025)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-slide="time_machine_intro"', html)
        self.assertIn('data-slide="time_machine_2023"', html)
        self.assertNotIn("time_machine_2022", html)
        self.assertNotIn("Theirs 2022", html)
        self.assertNotIn("time_machine_2025", html)
        self.assertIn("Mine 2023", html)

    def test_big_year_copy_is_bounded_by_story_year(self):
        """The biggest-year fact only claims the years up to the story year."""
        self._movie(self.user, "Long 2023", 2023, runtime=600)
        self._movie(self.user, "Short 2025", 2025, runtime=120)

        html = self.client.get(self.url).content.decode()

        self.assertIn("Your biggest year up to 2025: 10 hours.", html)

    def test_no_earlier_years_is_empty(self):
        """Nothing before the story year gives an empty 200."""
        self._movie(self.user, "Story year", 2025)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_year_out_of_range(self):
        """A future year is a 404."""
        self.assertEqual(self.client.get("/wrapped/3000/time-machine").status_code, 404)

    def test_story_page_loads_it_with_htmx(self):
        """The placeholder fetches the partial on load."""
        self._movie(self.user, "Story year", 2025)

        html = self.client.get(reverse("wrapped_year", args=[2025])).content.decode()

        self.assertRegex(
            html,
            r'id="time-machine"\s+hx-get="/wrapped/2025/time-machine"\s+'
            r'hx-trigger="load"\s+hx-swap="innerHTML"',
        )
