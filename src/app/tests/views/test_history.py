from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    BasicMedia,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)


class HistoryModalViewTests(TestCase):
    """Test the history modal view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/image.jpg",
        )
        self.movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )

        self.movie.status = Status.COMPLETED.value
        self.movie.progress = 1
        self.movie.score = 8
        self.movie.save()

    def test_history_modal_view(self):
        """Test the history modal view."""
        response = self.client.get(
            reverse(
                "history_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "238",
                },
            )
            + "?return_url=/home",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/fill_history.html")

        self.assertIn("timeline", response.context)
        self.assertGreater(len(response.context["timeline"]), 0)

        first_entry = response.context["timeline"][0]
        self.assertIn("changes", first_entry)
        self.assertGreater(len(first_entry["changes"]), 0)


class DeleteHistoryRecordViewTests(TestCase):
    """Test the delete history record view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/image.jpg",
        )
        self.movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )

        self.movie.status = Status.COMPLETED.value
        self.movie.progress = 1
        self.movie.score = 8
        self.movie.save()

        self.history = self.movie.history.first()
        self.history_id = self.history.history_id

        # Manually update the history_user field
        self.history.history_user = self.user
        self.history.save()

    def test_delete_history_record(self):
        """Test deleting a history record."""
        response = self.client.delete(
            reverse(
                "delete_history_record",
                kwargs={
                    "media_type": MediaTypes.MOVIE.value,
                    "history_id": self.history_id,
                },
            ),
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            self.movie.history.filter(history_id=self.history_id).count(),
            0,
        )

    def test_delete_nonexistent_history_record(self):
        """Test deleting a nonexistent history record."""
        response = self.client.delete(
            reverse(
                "delete_history_record",
                kwargs={
                    "media_type": MediaTypes.MOVIE.value,
                    "history_id": 999999,
                },
            ),
        )

        self.assertEqual(response.status_code, 404)


class EpisodePlayDeletionTests(TestCase):
    """Test removing individual episode plays from the history modal."""

    def setUp(self):
        """Create a season with one episode watched twice."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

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
        self.episode_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test TV Show",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        now = timezone.now()
        self.first_play = Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=now - timezone.timedelta(minutes=2),
        )
        self.second_play = Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=now,
        )

    def _history_modal_url(self):
        return reverse(
            "history_modal",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1668",
                "season_number": 1,
                "episode_number": 1,
            },
        )

    def _delete_play_url(self, play):
        return reverse(
            "delete_episode_play",
            kwargs={"media_type": MediaTypes.EPISODE.value, "play_id": play.id},
        )

    def test_creation_entry_links_to_play_deletion(self):
        """Each play's creation entry offers deleting the play itself."""
        response = self.client.get(self._history_modal_url(), {"return_url": "/"})

        timeline = response.context["timeline"]
        play_ids = {entry.get("play_id") for entry in timeline}
        self.assertEqual(play_ids, {self.first_play.id, self.second_play.id})
        self.assertContains(response, self._delete_play_url(self.second_play))

    def test_play_without_history_is_still_listed(self):
        """A play whose history was deleted stays visible and removable."""
        self.second_play.history.all().delete()

        response = self.client.get(self._history_modal_url(), {"return_url": "/"})

        orphans = [e for e in response.context["timeline"] if e.get("orphan_play")]
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0]["play_id"], self.second_play.id)
        self.assertContains(response, self._delete_play_url(self.second_play))

    def test_delete_play_removes_episode_and_rerenders_modal(self):
        """Deleting a play removes the Episode row, not just its history."""
        response = self.client.delete(
            self._delete_play_url(self.second_play) + "?return_url=/",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Episode.objects.filter(id=self.second_play.id).exists())
        self.assertTrue(Episode.objects.filter(id=self.first_play.id).exists())
        self.assertTemplateUsed(response, "app/components/fill_history.html")
        self.assertEqual(response.context["total_medias"], 1)

    def test_deleted_play_leaves_recently_watched(self):
        """A removed play no longer appears in Recently Watched."""
        self.client.delete(self._delete_play_url(self.second_play))

        recently_watched = BasicMedia.objects.get_recently_watched(
            self.user,
            items_limit=20,
        )
        episode_ids = [
            entry.last_watched_episode.id for entry in recently_watched["items"]
        ]
        self.assertEqual(episode_ids, [self.first_play.id])

    def test_cannot_delete_other_users_play(self):
        """Plays belonging to another user are not found."""
        other = get_user_model().objects.create_user(username="other")
        self.client.logout()
        self.client.force_login(other)

        response = self.client.delete(self._delete_play_url(self.second_play))

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Episode.objects.filter(id=self.second_play.id).exists())


class AnimeEpisodePlayHistoryTests(TestCase):
    """Test anime episode plays in the history modal."""

    def setUp(self):
        """Create an anime season with one undated episode play."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        series_item = Item.objects.create(
            media_id="371310",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Mushoku Tensei",
            image="http://example.com/image.jpg",
        )
        series = AnimeSeries.objects.create(
            item=series_item,
            user=self.user,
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
            user=self.user,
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
        self.play = AnimeEpisode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=None,
        )

    def test_undated_play_is_listed_and_removable(self):
        """An anime play watched without a date still gets a creation entry."""
        response = self.client.get(
            reverse(
                "history_modal",
                kwargs={
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.ANIME_EPISODE.value,
                    "media_id": "371310",
                    "season_number": 3,
                    "episode_number": 1,
                },
            ),
            {"return_url": "/"},
        )

        play_ids = [entry.get("play_id") for entry in response.context["timeline"]]
        self.assertEqual(play_ids, [self.play.id])
        self.assertContains(
            response,
            reverse(
                "delete_episode_play",
                kwargs={
                    "media_type": MediaTypes.ANIME_EPISODE.value,
                    "play_id": self.play.id,
                },
            ),
        )
