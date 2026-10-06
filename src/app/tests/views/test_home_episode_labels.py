from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Episode, Item, MediaTypes, Season, Sources, Status

SEASON_METADATA = {
    "episodes": [
        {"episode_number": number, "name": f"Episode {name}"}
        for number, name in ((1, "One"), (2, "Two"), (3, "Three"), (4, "Four"))
    ],
}


def fake_get_media_metadata(
    media_type,
    _media_id,
    _source,
    _season_numbers=None,
    _episode_number=None,
):
    """Return the same season metadata for every call."""
    if media_type == MediaTypes.SEASON.value:
        return SEASON_METADATA
    return {
        "season/1": SEASON_METADATA,
        "title": "Test TV Show",
        "image": "http://example.com/image.jpg",
        "details": {"seasons": 1},
        "related": {"seasons": []},
    }


class HomeEpisodeLabelTests(TestCase):
    """Home must not wait for provider metadata to render.

    Episode names on the Continue and Recently watched cards come from the
    provider's season metadata. When it is not cached (it expires after 24
    hours), Home renders without the names and each card loads them after
    the page is shown.
    """

    def setUp(self):
        """Create a user with one in-progress season (episodes 1-3 watched)."""
        cache.clear()
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=fake_get_media_metadata,
        ):
            season_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Test TV Show",
                image="http://example.com/image.jpg",
                season_number=1,
            )
            self.season = Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            now = timezone.now()
            for number in range(1, 4):
                episode_item = Item.objects.create(
                    media_id="1668",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    title="Test TV Show",
                    image="http://example.com/image.jpg",
                    season_number=1,
                    episode_number=number,
                )
                self.last_episode = Episode.objects.create(
                    item=episode_item,
                    related_season=self.season,
                    end_date=now - timezone.timedelta(hours=4 - number),
                )
        cache.clear()

        self.next_label_url = reverse(
            "episode_label",
            args=[MediaTypes.SEASON.value, self.season.id],
        )
        self.recent_label_url = f"{self.next_label_url}?episode={self.last_episode.id}"

    def _cache_season_metadata(self):
        cache.set(f"{Sources.TMDB.value}_{MediaTypes.TV.value}_1668", {"title": "x"})
        cache.set(
            f"{Sources.TMDB.value}_{MediaTypes.SEASON.value}_1668_1",
            SEASON_METADATA,
        )

    def test_cold_cache_home_makes_no_provider_requests(self):
        """Home with an empty metadata cache renders without calling providers."""
        with (
            patch("app.providers.services.session.get") as mock_get,
            patch("app.providers.services.session.post") as mock_post,
        ):
            response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        mock_get.assert_not_called()
        mock_post.assert_not_called()
        self.assertNotContains(response, "Episode Four")
        self.assertContains(response, f'hx-get="{self.next_label_url}"')
        self.assertContains(response, f'hx-get="{self.recent_label_url}"')

    def test_warm_cache_home_shows_episode_names_inline(self):
        """With cached metadata the names are in the page and nothing loads later."""
        self._cache_season_metadata()

        response = self.client.get(reverse("home"))

        self.assertContains(response, "Episode Four")
        self.assertContains(response, "Episode Three")
        self.assertNotContains(response, self.next_label_url)

    def test_next_episode_label_fetches_metadata(self):
        """The deferred Continue label fetches the metadata and shows the name."""
        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=fake_get_media_metadata,
        ):
            response = self.client.get(self.next_label_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Episode Four")
        self.assertContains(response, "E4")
        self.assertNotContains(response, "hx-get")

    def test_recent_episode_label_fetches_metadata(self):
        """The deferred Recently watched label names the watched episode."""
        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=fake_get_media_metadata,
        ):
            response = self.client.get(self.recent_label_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "S1E3")
        self.assertContains(response, "Episode Three")
        self.assertNotContains(response, "hx-get")

    def test_episode_label_of_another_user_is_not_found(self):
        """A user cannot load labels for someone else's season."""
        other = {"username": "other", "password": "12345"}
        get_user_model().objects.create_user(**other)
        self.client.login(**other)

        response = self.client.get(self.next_label_url)

        self.assertEqual(response.status_code, 404)
