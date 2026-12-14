import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)


class CreateMedia(TestCase):
    """Test the creation of media objects through views."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.external_credentials = {"username": "test2", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.external_user = get_user_model().objects.create_user(
            **self.external_credentials
        )
        self.client.login(**self.credentials)

    @override_settings(MEDIA_ROOT=("create_media"))
    def test_create_anime(self):
        """Test the creation of a TV object."""
        Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
        )
        self.client.post(
            reverse("media_save"),
            {
                "media_id": "1",
                "source": Sources.MAL.value,
                "media_type": MediaTypes.ANIME.value,
                "status": Status.PLANNING.value,
                "progress": 0,
                "repeats": 0,
            },
        )
        self.assertEqual(
            Anime.objects.filter(item__media_id="1", user=self.user).exists(),
            True,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_create_animeseries(self, mock_get_metadata):
        """Test the creation of an AnimeSeries object through views."""
        mock_get_metadata.return_value = {
            "title": "My Hero Academia",
            "image": "http://example.com/image.jpg",
        }
        Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
        )
        self.client.post(
            reverse("media_save"),
            {
                "media_id": "305074",
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SERIES.value,
                "status": Status.PLANNING.value,
            },
        )
        self.assertEqual(
            AnimeSeries.objects.filter(
                item__media_id="305074",
                user=self.user,
            ).exists(),
            True,
        )

    @override_settings(MEDIA_ROOT=("create_media"))
    def test_create_tv(self):
        """Test the creation of a TV object through views."""
        Item.objects.create(
            media_id="5895",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Friends",
            image="http://example.com/image.jpg",
        )
        self.client.post(
            reverse("media_save"),
            {
                "media_id": "5895",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.TV.value,
                "status": Status.PLANNING.value,
            },
        )
        self.assertEqual(
            TV.objects.filter(item__media_id="5895", user=self.user).exists(),
            True,
        )

    def test_create_season(self):
        """Test the creation of a Season through views."""
        Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.client.post(
            reverse("media_save"),
            {
                "media_id": "1668",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.SEASON.value,
                "season_number": 1,
                "status": Status.PLANNING.value,
            },
        )
        self.assertEqual(
            Season.objects.filter(item__media_id="1668", user=self.user).exists(),
            True,
        )

    def test_create_episodes(self):
        """Test the creation of Episode through views."""
        self.client.post(
            reverse("episode_save"),
            {
                "media_id": "1668",
                "season_number": 1,
                "episode_number": 1,
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.SEASON.value,
                "date": "2023-06-01T00:00",
            },
        )
        self.assertEqual(
            Episode.objects.filter(
                item__media_id="1668",
                related_season__user=self.user,
                item__episode_number=1,
            ).exists(),
            True,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_create_anime_episode(self, mock_get_metadata):
        """Test creating an AnimeEpisode through views, season already tracked."""

        def fake_get_media_metadata(media_type, *_args, **_kwargs):
            if media_type == "anime_series_with_seasons":
                return {
                    "season/1": {
                        "title": "My Hero Academia",
                        "season_number": 1,
                        "episodes": [
                            {
                                "episode_number": 1,
                                "image": "http://example.com/ep1.jpg",
                            },
                        ],
                    },
                }
            return {
                "title": "My Hero Academia",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "image": "http://example.com/ep1.jpg"}
                ],
            }

        mock_get_metadata.side_effect = fake_get_media_metadata
        series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
        )
        series = AnimeSeries.objects.create(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=1,
            image="http://example.com/season.jpg",
        )
        AnimeSeason.objects.create(
            item=season_item,
            user=self.user,
            related_series=series,
            status=Status.IN_PROGRESS.value,
        )

        self.client.post(
            reverse("episode_save"),
            {
                "media_id": "305074",
                "season_number": 1,
                "episode_number": 1,
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SEASON.value,
            },
        )
        self.assertEqual(
            AnimeEpisode.objects.filter(
                item__media_id="305074",
                related_season__user=self.user,
                item__episode_number=1,
            ).exists(),
            True,
        )

    @patch("app.providers.services.get_media_metadata")
    def test_create_anime_episode_creates_missing_season(self, mock_get_metadata):
        """Test episode_save creates the AnimeSeason first when it doesn't exist yet."""
        series_item = Item.objects.create(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="My Hero Academia",
            image="http://example.com/image.jpg",
        )
        AnimeSeries.objects.create(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        def fake_get_media_metadata(media_type, *_args, **_kwargs):
            if media_type == "anime_series_with_seasons":
                return {
                    "season/1": {
                        "title": "My Hero Academia",
                        "season_number": 1,
                        "image": "http://example.com/season.jpg",
                        "episodes": [],
                    },
                }
            return {
                "title": "My Hero Academia",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "image": "http://example.com/ep1.jpg"},
                ],
            }

        mock_get_metadata.side_effect = fake_get_media_metadata

        self.client.post(
            reverse("episode_save"),
            {
                "media_id": "305074",
                "season_number": 1,
                "episode_number": 1,
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SEASON.value,
            },
        )

        self.assertEqual(
            AnimeEpisode.objects.filter(
                item__media_id="305074",
                related_season__user=self.user,
                item__episode_number=1,
            ).exists(),
            True,
        )
        season_item = Item.objects.get(
            media_id="305074",
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
        )
        self.assertEqual(season_item.title, "My Hero Academia")
        self.assertEqual(season_item.image, "http://example.com/season.jpg")


class EditMedia(TestCase):
    """Test the editing of media objects through views."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.external_credentials = {"username": "test2", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.external_user = get_user_model().objects.create_user(
            **self.external_credentials
        )
        self.client.login(**self.credentials)

    def test_edit_form_ignores_posted_score(self):
        """The track form no longer edits the score.

        Score is one value per item, set only from the YOUR SCORE card on the
        details page (update_media_score). A save from the track modal must
        leave it untouched, and must never blank it on every repeat.
        """
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Perfect Blue",
            image="http://example.com/image.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            score=9,
            progress=1,
            status=Status.COMPLETED.value,
            notes="Nice",
            start_date=dt.datetime(2023, 6, 1, 0, 0, tzinfo=dt.UTC),
            end_date=dt.datetime(2023, 6, 1, 0, 0, tzinfo=dt.UTC),
        )

        self.client.post(
            reverse("media_save"),
            {
                "instance_id": movie.id,
                "media_id": "10494",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "score": 10,
                "progress": 1,
                "status": Status.COMPLETED.value,
                "notes": "Nice",
            },
        )
        self.assertEqual(Movie.objects.get(item__media_id="10494").score, 9)

    def test_cannot_edit_another_users_media(self):
        """Test users cannot edit another user's media by instance ID."""
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Perfect Blue",
            image="http://example.com/image.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.external_user,
            score=9,
            progress=0,
            status=Status.PLANNING.value,
            notes="Nice",
        )

        response = self.client.post(
            reverse("media_save"),
            {
                "instance_id": movie.id,
                "media_id": "10494",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "score": 10,
                "progress": 0,
                "status": Status.PLANNING.value,
                "notes": "Changed",
            },
        )

        self.assertEqual(response.status_code, 404)
        movie.refresh_from_db()
        self.assertEqual(movie.score, 9)
        self.assertEqual(movie.notes, "Nice")

    def test_cannot_update_another_users_media_score(self):
        """Test users cannot update another user's score by instance ID."""
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Perfect Blue",
            image="http://example.com/image.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.external_user,
            score=9,
            progress=0,
            status=Status.PLANNING.value,
        )

        response = self.client.post(
            reverse(
                "update_media_score",
                kwargs={
                    "media_type": MediaTypes.MOVIE.value,
                    "instance_id": movie.id,
                },
            ),
            {"score": 10},
        )

        self.assertEqual(response.status_code, 404)
        movie.refresh_from_db()
        self.assertEqual(movie.score, 9)


class DeleteMedia(TestCase):
    """Test the deletion of media objects through views."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.external_credentials = {"username": "test2", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.external_user = get_user_model().objects.create_user(
            **self.external_credentials
        )
        self.client.login(**self.credentials)

        self.item_season = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.season = Season.objects.create(
            item=self.item_season,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        self.item_ep = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        self.episode = Episode.objects.create(
            item=self.item_ep,
            related_season=self.season,
            end_date=dt.datetime(2023, 6, 1, 0, 0, tzinfo=dt.UTC),
        )

    def test_delete_tv(self):
        """Test the deletion of a tv through views."""
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        tv_obj = TV.objects.get(user=self.user)

        self.client.post(
            reverse("media_delete"),
            data={
                "instance_id": tv_obj.id,
                "media_type": MediaTypes.TV.value,
            },
        )

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)

    def test_delete_season(self):
        """Test the deletion of a season through views."""
        self.client.post(
            reverse(
                "media_delete",
            ),
            data={"instance_id": self.season.id, "media_type": MediaTypes.SEASON.value},
        )

        self.assertEqual(Season.objects.filter(user=self.user).count(), 0)
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            0,
        )

    def test_cannot_delete_another_users_media(self):
        """Test users cannot delete another user's media by instance ID."""
        item = Item.objects.create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Perfect Blue",
            image="http://example.com/image.jpg",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.external_user,
            progress=0,
            status=Status.PLANNING.value,
        )

        response = self.client.post(
            reverse("media_delete"),
            data={
                "instance_id": movie.id,
                "media_type": MediaTypes.MOVIE.value,
            },
        )

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Movie.objects.filter(id=movie.id).exists())

    def test_unwatch_episode(self):
        """Test unwatching of an episode through views."""
        self.client.post(
            reverse("media_delete"),
            data={
                "instance_id": self.episode.id,
                "media_type": MediaTypes.EPISODE.value,
            },
        )

        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            0,
        )

    def _create_anime_episode(self, user):
        series_item = Item.objects.create(
            media_id="371310",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Mushoku Tensei",
            image="http://example.com/image.jpg",
        )
        series = AnimeSeries.objects.create(
            item=series_item,
            user=user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="371310",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Mushoku Tensei",
            image="http://example.com/image.jpg",
            season_number=3,
        )
        season = AnimeSeason.objects.create(
            item=season_item,
            user=user,
            related_series=series,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="371310",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            title="Mushoku Tensei",
            image="http://example.com/image.jpg",
            season_number=3,
            episode_number=1,
        )
        return AnimeEpisode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=dt.datetime(2026, 9, 1, 0, 0, tzinfo=dt.UTC),
        )

    def test_unwatch_anime_episode(self):
        """Test unwatching of an anime episode through views."""
        episode = self._create_anime_episode(self.user)

        response = self.client.post(
            reverse("media_delete"),
            data={
                "instance_id": episode.id,
                "media_type": MediaTypes.ANIME_EPISODE.value,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(AnimeEpisode.objects.filter(id=episode.id).exists())

    def test_cannot_unwatch_another_users_anime_episode(self):
        """Test users cannot delete another user's anime episode."""
        episode = self._create_anime_episode(self.external_user)

        response = self.client.post(
            reverse("media_delete"),
            data={
                "instance_id": episode.id,
                "media_type": MediaTypes.ANIME_EPISODE.value,
            },
        )

        self.assertEqual(response.status_code, 404)
        self.assertTrue(AnimeEpisode.objects.filter(id=episode.id).exists())
