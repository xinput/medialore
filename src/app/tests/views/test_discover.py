"""Tests for the Discover page and its lazy row endpoint."""

import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.discover.rows import Card, DiscoverLayout, RowNotFound, RowSpec
from app.models import MediaTypes, Sources, Status
from app.providers.services import ProviderAPIError

LAYOUT = DiscoverLayout(
    rows=[
        RowSpec("netflix-tv", "Netflix top 10 · TV"),
        RowSpec("popular-8", "Popular on Netflix"),
        RowSpec("picked", "Picked for you"),
    ],
    needs_region=False,
    needs_services=False,
)


def tmdb_card(**kwargs):
    """Return a TMDB movie card with sensible defaults."""
    values = {
        "media_type": MediaTypes.MOVIE.value,
        "media_id": "603",
        "source": Sources.TMDB.value,
        "title": "The Matrix",
        "image": "https://image.tmdb.org/t/p/w500/matrix.jpg",
        "year": 1999,
        "track_key": (Sources.TMDB.value, MediaTypes.MOVIE.value, "603"),
    }
    values.update(kwargs)
    return Card(**values)


class DiscoverTestCase(TestCase):
    """Log in a user with a region set."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.user.watch_provider_region = "US"
        self.user.save()
        self.client.login(**self.credentials)


class DiscoverPageTests(DiscoverTestCase):
    """The page shell renders one lazy placeholder per row."""

    @patch("app.views.discover.row_specs", return_value=LAYOUT)
    def test_page_renders_row_placeholders(self, _):
        """Each row gets an hx-get to its row URL, triggered on load."""
        response = self.client.get(reverse("discover"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/discover.html")
        content = response.content.decode()
        for spec in LAYOUT.rows:
            url = reverse("discover_row", args=[spec.key])
            self.assertIn(f'hx-get="{url}"', content)
            self.assertContains(response, spec.title)
        self.assertEqual(content.count('hx-trigger="load"'), len(LAYOUT.rows))
        self.assertNotContains(response, "Set your region")

    @patch("app.views.discover.row_specs", return_value=LAYOUT)
    def test_rail_buttons_start_disabled(self, _):
        """Prev/next start disabled; rails.js enables them for a scrolling rail."""
        response = self.client.get(reverse("discover"))

        content = response.content.decode()
        for spec in LAYOUT.rows:
            rail = f"discover-rail-{spec.key}"
            for attr in ("data-rail-prev", "data-rail-next"):
                self.assertRegex(content, rf'{attr}="{rail}"\s+disabled')
            self.assertIn(f'data-rail-id="{rail}"', content)

    def test_page_region_prompt(self):
        """An unset region shows a prompt linking to preferences."""
        self.user.watch_provider_region = "UNSET"
        self.user.save()

        response = self.client.get(reverse("discover"))

        self.assertContains(response, "Set your region")
        self.assertContains(response, f'href="{reverse("preferences")}"')
        self.assertNotContains(response, reverse("discover_row", args=["netflix-tv"]))
        self.assertContains(response, reverse("discover_row", args=["picked"]))

    @patch(
        "app.views.discover.row_specs",
        return_value=DiscoverLayout(
            rows=[
                RowSpec("netflix-tv", "Netflix top 10 · TV"),
                RowSpec("picked", "Picked for you"),
            ],
            needs_region=False,
            needs_services=True,
        ),
    )
    def test_page_services_prompt(self, _):
        """No streaming services shows a prompt linking to preferences."""
        response = self.client.get(reverse("discover"))

        self.assertContains(response, "Pick your streaming services")
        self.assertContains(response, f'href="{reverse("preferences")}"')
        self.assertNotContains(response, "Set your region")

    def test_nav_has_discover_link(self):
        """The main menu links to the Discover page."""
        response = self.client.get(reverse("home"))

        self.assertContains(response, f'href="{reverse("discover")}"')

    def test_requires_login(self):
        """Anonymous users are sent to the login page."""
        self.client.logout()

        for url in (
            reverse("discover"),
            reverse("discover_row", args=["picked"]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("account_login"), response["Location"])


class DiscoverRowTests(DiscoverTestCase):
    """The row endpoint renders cards, errors and retries."""

    @patch("app.views.discover.build_row")
    def test_row_renders_cards(self, build_row):
        """Netflix cards show their rank; personal cards show the reason."""
        build_row.return_value = [
            tmdb_card(rank=1),
            tmdb_card(
                media_id="1399",
                media_type=MediaTypes.TV.value,
                title="Game of Thrones",
                reason=["Andor"],
                providers=[
                    {
                        "provider_name": "Max",
                        "image": "https://image.tmdb.org/t/p/w92/max.jpg",
                    },
                ],
            ),
            Card(
                media_type=MediaTypes.TV.value,
                media_id=None,
                source=Sources.TMDB.value,
                title="Unmatched Show",
                image="",
                rank=3,
            ),
        ]

        response = self.client.get(reverse("discover_row", args=["netflix-tv"]))

        self.assertEqual(response.status_code, 200)
        build_row.assert_called_once_with(self.user, "netflix-tv")
        self.assertContains(response, "#1")
        self.assertContains(response, "because you watched Andor")
        self.assertContains(response, "The Matrix")
        self.assertContains(response, "1999")
        self.assertContains(response, 'alt="Max"')
        self.assertContains(response, "/details/tmdb/movie/603/")
        self.assertContains(response, "Unmatched Show")
        # Title-only card: no details link and no planning button.
        self.assertNotContains(response, "/unmatched-show")
        self.assertContains(response, "data-discover-plan", count=2)

    @patch("app.views.discover.build_row")
    def test_row_type_badges(self, build_row):
        """Cards show a Film, TV or Anime badge."""
        build_row.return_value = [
            tmdb_card(title="Movie One"),
            tmdb_card(media_id="1399", media_type=MediaTypes.TV.value),
            tmdb_card(
                media_id="1429",
                media_type=MediaTypes.TV.value,
                is_anime=True,
                track_key=(Sources.MAL.value, MediaTypes.ANIME.value, "16498"),
            ),
        ]

        response = self.client.get(reverse("discover_row", args=["picked"]))

        badges = re.findall(
            r"data-discover-type-badge[^>]*>\s*(\w+)\s*<",
            response.content.decode(),
        )
        self.assertEqual(badges, ["Film", "TV", "Anime"])

    @patch("app.views.discover.build_row", return_value=[])
    def test_row_empty_state(self, _):
        """A row without cards renders a short line, not an empty box."""
        response = self.client.get(reverse("discover_row", args=["picked"]))

        self.assertContains(response, "Nothing to show here yet")

    @patch("app.views.discover.build_row", return_value=[])
    @patch(
        "app.discover.rows.tmdb.watch_provider_regions",
        return_value=[("", "Disabled"), ("US", "United States of America")],
    )
    def test_netflix_row_empty_state_names_country(self, _regions, _rows):
        """An empty Netflix row says which country has no top 10 yet."""
        for key in ("netflix-tv", "netflix-film"):
            with self.subTest(key=key):
                response = self.client.get(reverse("discover_row", args=[key]))
                self.assertContains(
                    response, "No Netflix top 10 for United States of America yet"
                )
                self.assertNotContains(response, "Nothing to show here yet")

    @patch("app.views.discover.build_row", return_value=[])
    @patch(
        "app.discover.rows.tmdb.watch_provider_regions",
        side_effect=ProviderAPIError("tmdb", Exception("500")),
    )
    def test_netflix_row_empty_state_falls_back_to_code(self, _regions, _rows):
        """Without region names the empty Netflix row shows the region code."""
        response = self.client.get(reverse("discover_row", args=["netflix-tv"]))

        self.assertContains(response, "No Netflix top 10 for US yet")

    @patch("app.views.discover.build_row")
    def test_row_tracked_badge_replaces_planning_button(self, build_row):
        """A tracked card shows its status instead of + Planning."""
        build_row.return_value = [tmdb_card(tracked_status=Status.COMPLETED.value)]

        response = self.client.get(reverse("discover_row", args=["popular-8"]))

        self.assertContains(response, "Tracked · Completed")
        self.assertNotContains(response, "data-discover-plan")

    @patch("app.views.discover.build_row", side_effect=ProviderAPIError("tmdb", None))
    def test_row_provider_error_renders_retry(self, _):
        """A provider failure renders a retry button for the same row."""
        url = reverse("discover_row", args=["popular-8"])

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Couldn't load this row")
        self.assertContains(response, f'hx-get="{url}"')

    @patch("app.discover.rows.personal.seeds", return_value=[])
    def test_stale_byw_row_renders_empty_state(self, _):
        """A byw row whose seed vanished renders the empty state, not a 404."""
        response = self.client.get(reverse("discover_row", args=["byw-movie-603"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing to show here yet")

    def test_malformed_byw_key_404(self):
        """A malformed byw key is still a 404."""
        for key in ("byw-book-1", "byw-movie"):
            with self.subTest(key=key):
                response = self.client.get(reverse("discover_row", args=[key]))
                self.assertEqual(response.status_code, 404)

    @patch("app.views.discover.row_specs", return_value=LAYOUT)
    def test_page_has_row_error_handler(self, _):
        """The page loads the row error handler and its retry markup."""
        response = self.client.get(reverse("discover"))

        self.assertContains(response, "js/discover.js")
        self.assertContains(response, 'id="discover-row-retry"')
        self.assertContains(response, "Couldn't load this row.")

    @patch("app.views.discover.build_row", side_effect=RowNotFound("nope"))
    def test_row_unknown_key_404(self, _):
        """An unknown row key is a 404."""
        response = self.client.get(reverse("discover_row", args=["nope"]))

        self.assertEqual(response.status_code, 404)


class DiscoverCardExtraTests(DiscoverTestCase):
    """Cards without year or providers load them lazily, one card at a time."""

    @patch("app.views.discover.build_row")
    def test_bare_card_gets_lazy_placeholder(self, build_row):
        """A card without year or providers asks for them when revealed."""
        build_row.return_value = [tmdb_card(year=None), tmdb_card(media_id="604")]

        response = self.client.get(reverse("discover_row", args=["popular-8"]))

        url = reverse("discover_card_extra", args=["movie", 603])
        self.assertContains(response, f'hx-get="{url}"', count=1)
        self.assertContains(response, 'hx-trigger="revealed"', count=1)
        self.assertRegex(
            response.content.decode(),
            rf'hx-get="{url}"\s+hx-trigger="revealed"\s+hx-swap="outerHTML"',
        )

    @patch("app.views.discover.build_row")
    def test_no_lazy_placeholder_without_region(self, build_row):
        """Without a region there is nothing to load, so no request is made."""
        for region in ("UNSET", ""):
            self.user.watch_provider_region = region
            self.user.save()
            build_row.return_value = [tmdb_card(year=None)]
            with self.subTest(region=region):
                response = self.client.get(reverse("discover_row", args=["picked"]))
                self.assertNotContains(response, 'hx-trigger="revealed"')

    @patch("app.discover.rows.tmdb.movie")
    def test_extra_renders_year_and_logos(self, movie):
        """The fragment shows the year and the region's providers."""
        self.user.streaming_services = [337]
        self.user.save()
        movie.return_value = {
            "details": {"release_date": "1999-03-31"},
            "providers": {
                "US": {
                    "flatrate": [
                        {
                            "provider_id": 8,
                            "provider_name": "Netflix",
                            "logo_path": "/n.png",
                            "display_priority": 0,
                        },
                        {
                            "provider_id": 337,
                            "provider_name": "Disney Plus",
                            "logo_path": "/d.png",
                            "display_priority": 1,
                        },
                    ],
                },
            },
        }

        response = self.client.get(reverse("discover_card_extra", args=["movie", 603]))

        self.assertEqual(response.status_code, 200)
        movie.assert_called_once_with("603")
        self.assertContains(response, "1999")
        content = response.content.decode()
        self.assertLess(
            content.index('alt="Disney Plus"'),
            content.index('alt="Netflix"'),
        )

    @patch(
        "app.discover.rows.tmdb.tv",
        side_effect=ProviderAPIError("tmdb", Exception("500")),
    )
    def test_extra_provider_error_renders_empty(self, _):
        """A TMDB failure returns an empty 200 fragment."""
        response = self.client.get(reverse("discover_card_extra", args=["tv", 1399]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().strip(), "")

    @patch("app.discover.rows.tmdb.movie")
    def test_extra_validates_input(self, movie):
        """Bad media types are 400, non-numeric ids 404, and no TMDB call."""
        for path, status in (
            ("/discover/card/anime/603", 400),
            ("/discover/card/movie/0", 400),
            ("/discover/card/movie/abc", 404),
            ("/discover/card/movie/-1", 404),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, status)
        movie.assert_not_called()

    @patch("app.discover.rows.tmdb.movie")
    def test_extra_without_region_404(self, movie):
        """Without a region the endpoint has nothing to show."""
        self.user.watch_provider_region = "UNSET"
        self.user.save()

        response = self.client.get(reverse("discover_card_extra", args=["movie", 603]))

        self.assertEqual(response.status_code, 404)
        movie.assert_not_called()

    def test_extra_requires_login_and_get(self):
        """Anonymous users are redirected; POST is not allowed."""
        url = reverse("discover_card_extra", args=["movie", 603])
        self.assertEqual(self.client.post(url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
