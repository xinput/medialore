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

    @patch("app.views.discover.build_row", side_effect=RowNotFound("nope"))
    def test_row_unknown_key_404(self, _):
        """An unknown row key is a 404."""
        response = self.client.get(reverse("discover_row", args=["nope"]))

        self.assertEqual(response.status_code, 404)
