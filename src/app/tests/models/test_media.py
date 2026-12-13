from datetime import UTC, datetime
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    Anime,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class MediaModel(TestCase):
    """Test the custom save of the Media model."""

    def setUp(self):
        """Create a user."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        item_anime = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cowboy Bebop",
            image="http://example.com/image.jpg",
        )

        self.anime = Anime.objects.create(
            item=item_anime,
            user=self.user,
            status=Status.PLANNING.value,
        )

    def test_completed_progress(self):
        """When completed, the progress should be the total number of episodes."""
        self.anime.status = Status.COMPLETED.value
        self.anime.save()
        self.assertEqual(
            Anime.objects.get(item__media_id="1", user=self.user).progress,
            26,
        )

    def test_progress_is_max(self):
        """When progress is maximum number of episodes.

        Status should be completed and end_date the current date if not specified.
        """
        self.anime.status = Status.IN_PROGRESS.value
        self.anime.progress = 26
        self.anime.save()

        self.assertEqual(
            Anime.objects.get(item__media_id="1", user=self.user).status,
            Status.COMPLETED.value,
        )
        self.assertIsNotNone(
            Anime.objects.get(item__media_id="1", user=self.user).end_date,
        )

    def test_progress_bigger_than_max(self):
        """When progress is bigger than max, it should be set to max."""
        self.anime.status = Status.IN_PROGRESS.value
        self.anime.progress = 30
        self.anime.save()
        self.assertEqual(
            Anime.objects.get(item__media_id="1", user=self.user).progress,
            26,
        )

    def test_score_syncs_to_repeats(self):
        """Rating one repeat should update the score on every other repeat.

        Score represents the user's rating of the movie/show as a whole, not
        of one specific watch-through.
        """
        repeat = Anime.objects.create(
            item=self.anime.item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

        self.anime.score = 8
        self.anime.save()

        self.assertEqual(
            Anime.objects.get(id=repeat.id).score,
            8,
        )

    def test_score_sync_overwrites_other_repeats_score(self):
        """Re-rating from any repeat should overwrite every repeat's score."""
        repeat = Anime.objects.create(
            item=self.anime.item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=5,
        )

        repeat.score = 9
        repeat.save()

        self.assertEqual(
            Anime.objects.get(id=self.anime.id).score,
            9,
        )

    def test_new_unrated_repeat_keeps_existing_score(self):
        """Logging a rewatch without a score must not wipe the item's rating.

        The new row inherits the score the other repeats already carry.
        """
        self.anime.score = 8
        self.anime.save()

        repeat = Anime.objects.create(
            item=self.anime.item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        self.assertEqual(Anime.objects.get(id=self.anime.id).score, 8)
        self.assertEqual(Anime.objects.get(id=repeat.id).score, 8)

    def test_fresh_completed_track_backdates_progressed_at_to_end_date(self):
        """A fresh Completed track with an explicit end_date backdates progressed_at.

        Mirrors exactly how media_save constructs a fresh instance (model(item=,
        user=) with no progress/status kwargs, then a form assigns status/end_date
        before the first-ever save) - not Anime.objects.create() with kwargs, which
        would set status at construction and never trigger this path at all.
        """
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="http://example.com/image.jpg",
        )
        movie = Movie(item=item, user=self.user)
        movie.status = Status.COMPLETED.value
        movie.end_date = datetime(2003, 5, 21, tzinfo=UTC)
        movie.save()

        saved = Movie.objects.get(id=movie.id)
        self.assertEqual(saved.progress, 1)
        self.assertEqual(saved.progressed_at, datetime(2003, 5, 21, tzinfo=UTC))

    def test_fresh_in_progress_track_keeps_live_progressed_at(self):
        """A fresh non-Completed track (no end_date) keeps progressed_at as now.

        Guards against the backdate hook firing when there's nothing to
        backdate to.
        """
        item = Item.objects.create(
            media_id="604",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix Reloaded",
            image="http://example.com/image.jpg",
        )
        movie = Movie(item=item, user=self.user)
        movie.status = Status.IN_PROGRESS.value
        movie.save()

        saved = Movie.objects.get(id=movie.id)
        self.assertIsNone(saved.end_date)
        self.assertIsNotNone(saved.progressed_at)
