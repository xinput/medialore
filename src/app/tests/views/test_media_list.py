from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Anime,
    AnimeSeries,
    Game,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)
from app.templatetags import app_tags
from users.forms import UserUpdateForm


class MediaListViewTests(TestCase):
    """Test the media list view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.external_credentials = {
            "username": "test2",
            "password": "12345",
            "profile_private": True,
        }
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.external_user = get_user_model().objects.create_user(
            **self.external_credentials
        )
        self.client.login(**self.credentials)

        movies_id = ["278", "238", "129", "424", "680"]
        num_completed = 3
        for i in range(1, 6):
            item = Item.objects.create(
                media_id=movies_id[i - 1],
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Test Movie {i}",
                image="http://example.com/image.jpg",
            )
            status = (
                Status.COMPLETED.value
                if i < num_completed
                else Status.IN_PROGRESS.value
            )
            Movie.objects.create(
                item=item,
                user=self.user,
                status=status,
                progress=1 if i < num_completed else 0,
                score=i,
            )

        anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cowboy Bebop",
            image="http://example.com/image.jpg",
        )
        Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

        animeseries_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
        )
        with patch(
            "app.models.providers.services.get_media_metadata",
            return_value={"max_progress": 0},
        ):
            AnimeSeries.objects.create(
                item=animeseries_item,
                user=self.user,
                status=Status.COMPLETED.value,
            )

    def test_media_list_view(self):
        """Test the media list view displays media items."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.MOVIE.value])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/media_list.html")

        self.assertIn("media_list", response.context)
        self.assertEqual(response.context["media_list"].paginator.count, 5)

        self.assertIn("sort_choices", response.context)
        self.assertIn("status_choices", response.context)
        self.assertEqual(response.context["media_type"], MediaTypes.MOVIE.value)
        self.assertEqual(
            response.context["media_type_plural"],
            app_tags.media_type_readable_plural(MediaTypes.MOVIE.value).lower(),
        )

    def test_media_list_with_filters(self):
        """Test the media list view with filters."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.MOVIE.value])
            + "?status=Completed&sort=score&layout=table",
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["current_status"],
            Status.COMPLETED.value,
        )
        self.assertEqual(response.context["current_sort"], "score")
        self.assertEqual(response.context["current_layout"], "table")

        self.assertEqual(response.context["media_list"].paginator.count, 2)

        self.user.refresh_from_db()
        self.assertEqual(self.user.movie_status, Status.COMPLETED.value)
        self.assertEqual(self.user.movie_sort, "score")
        self.assertEqual(self.user.movie_layout, "table")

    def test_media_list_htmx_request(self):
        """Test the media list view with HTMX request."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.MOVIE.value])
            + "?layout=grid",
            headers={"hx-request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/media_grid_items.html")

        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.MOVIE.value])
            + "?layout=table",
            headers={"hx-request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/media_table_items.html")

    def test_public_media_list_ignores_invalid_filters(self):
        """Test invalid public filters fall back to the target user's preferences."""
        self.external_user.profile_private = False
        self.external_user.save(update_fields=["profile_private"])

        response = self.client.get(
            reverse(
                "medialist", args=[self.external_user.username, MediaTypes.MOVIE.value]
            )
            + "?status=invalid&sort=bad_field&layout=invalid",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["current_status"], self.external_user.movie_status
        )
        self.assertEqual(
            response.context["current_sort"], self.external_user.movie_sort
        )
        self.assertEqual(
            response.context["current_layout"], self.external_user.movie_layout
        )

    def test_anonymous_user_can_view_public_media_list(self):
        """Test anonymous users can view public media lists."""
        self.external_user.profile_private = False
        self.external_user.save(update_fields=["profile_private"])
        self.client.logout()

        response = self.client.get(
            reverse(
                "medialist", args=[self.external_user.username, MediaTypes.MOVIE.value]
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("media_list", response.context)

    def test_profile_private_defaults_to_true(self):
        """Test new users have private profiles by default."""
        user = get_user_model().objects.create_user(
            username="private-default",
        )

        self.assertTrue(user.profile_private)

    def test_private_media_list(self):
        """Test the private media list view."""
        response = self.client.get(
            reverse(
                "medialist", args=[self.external_user.username, MediaTypes.MOVIE.value]
            )
        )
        self.assertEqual(response.status_code, 404)

        form = UserUpdateForm(
            data={"username": "test2", "profile_private": False},
            instance=self.external_user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        external_user = form.save()
        external_user.refresh_from_db()

        response = self.client.get(
            reverse(
                "medialist", args=[self.external_user.username, MediaTypes.MOVIE.value]
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("media_list", response.context)

    def test_animeseries_full_page_redirects_to_anime(self):
        """Test a full-page visit to animeseries redirects to anime."""
        response = self.client.get(
            reverse(
                "medialist", args=[self.user.username, MediaTypes.ANIME_SERIES.value]
            )
        )
        self.assertRedirects(
            response,
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value]),
            fetch_redirect_response=False,
        )

    def test_animeseries_htmx_request_is_not_redirected(self):
        """Test an HTMX request for animeseries is not redirected to anime."""
        response = self.client.get(
            reverse(
                "medialist", args=[self.user.username, MediaTypes.ANIME_SERIES.value]
            ),
            headers={"hx-request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["media_type"], MediaTypes.ANIME_SERIES.value)

    def test_anime_viewable_for_other_user_with_only_animeseries_enabled(self):
        """Test anime is reachable for a user with only animeseries_enabled=True."""
        self.external_user.profile_private = False
        self.external_user.anime_enabled = False
        self.external_user.animeseries_enabled = True
        self.external_user.save(
            update_fields=["profile_private", "anime_enabled", "animeseries_enabled"],
        )

        response = self.client.get(
            reverse(
                "medialist", args=[self.external_user.username, MediaTypes.ANIME.value]
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["media_type"], MediaTypes.ANIME.value)

    def test_merged_anime_page_shows_both_sections(self):
        """Test the merged Anime page builds both the movie and series sections."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/media_list_merged.html")
        self.assertIn("anime_section", response.context)
        self.assertIn("animeseries_section", response.context)
        self.assertEqual(
            response.context["anime_section"]["media_list"].paginator.count,
            1,
        )
        self.assertEqual(
            response.context["animeseries_section"]["media_list"].paginator.count,
            1,
        )

    def test_merged_anime_page_keeps_media_type_chips(self):
        """Test the Anime page has the phone chip row to switch media type.

        The merged template replaced the whole content block, so the chips
        (the only way to switch type on a phone) were missing there.
        """
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
        )

        self.assertContains(response, 'aria-label="Media types"')
        self.assertContains(
            response,
            reverse("medialist", args=[self.user.username, MediaTypes.MOVIE.value]),
        )

    def test_merged_anime_page_omits_animeseries_section_when_disabled(self):
        """Test the merged Anime page drops only the series section when it's off."""
        self.user.animeseries_enabled = False
        self.user.save(update_fields=["animeseries_enabled"])

        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("anime_section", response.context)
        self.assertNotIn("animeseries_section", response.context)

    def test_merged_anime_page_omits_anime_section_when_disabled(self):
        """Test the merged Anime page drops only the movie section when it's off."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])

        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("anime_section", response.context)
        self.assertIn("animeseries_section", response.context)

    def test_anime_htmx_request_uses_single_section_path(self):
        """Test HTMX request for anime uses the single-type partial, not merged page."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
            + "?layout=grid",
            headers={"hx-request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/media_grid_items.html")
        self.assertEqual(response.context["media_type"], MediaTypes.ANIME.value)

    def test_anime_list_page_search_bar_seeds_tvdb_value_not_legacy(self):
        """Test the merged Anime page's search bar defaults to the TVDB value."""
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.ANIME.value])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "value: 'animeseries'")
        self.assertNotContains(response, "value: 'anime'")

    def test_search_bar_normalizes_stale_legacy_anime_preference(self):
        """Test a stale last_search_type='anime' preference doesn't leak into search."""
        self.user.last_search_type = MediaTypes.ANIME.value
        self.user.save(update_fields=["last_search_type"])

        # The home page has no `media_type` in its context, so the search bar's
        # default falls back to `user.last_search_type` (unlike a medialist page,
        # which always has `media_type` set and would mask the stale preference).
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "value: 'animeseries'")
        self.assertNotContains(response, "value: 'anime'")


class MediaListUnitlessTypesTests(TestCase):
    """Media types without a progress unit (TV, games) must still render."""

    def setUp(self):
        """Create a user with an in-progress game that has progress."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        item = Item.objects.create(
            media_id="1942",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.GAME.value,
            title="Unitless Game",
            image="http://example.com/image.jpg",
        )
        Game.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=120,
        )

    def test_in_progress_game_list_renders(self):
        """Test the grid renders an in-progress card for a type with no unit.

        The card's progress caption used long_unit, which raised KeyError
        for TV and games and turned the whole library page into a 500.
        """
        response = self.client.get(
            reverse("medialist", args=[self.user.username, MediaTypes.GAME.value]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Unitless Game")
        # no dangling plural "s" where the unit would be
        self.assertNotRegex(response.content.decode(), r">\s*\S+\s+s\s*<")
