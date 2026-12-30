import json
from datetime import UTC, datetime

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from app.models import TV, Episode, Item, MediaTypes, Movie, Season, Sources, Status
from events.models import ResumePoint
from integrations import silo_state
from integrations.webhooks import resume

WATCHED_AT = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)


class SiloStateTests(TestCase):
    """Tests for the state the Silo plugin imports."""

    def setUp(self):
        """Create a user with a webhook token."""
        self.client = Client()
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("silo_state", kwargs={"token": "test-token"})

    def get(self, **query):
        """Return the JSON answer to a state request."""
        response = self.client.get(self.url, query)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def add_movie(
        self, media_id, *, status=Status.COMPLETED.value, end_date=WATCHED_AT
    ):
        """Track a movie for the user and return the row."""
        item, _ = Item.objects.get_or_create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={"title": f"Movie {media_id}", "image": "https://image.url"},
        )
        # bulk_create skips the metadata lookups of Movie.save.
        (movie,) = Movie.objects.bulk_create(
            [Movie(item=item, user=self.user, status=status, end_date=end_date)],
        )
        return movie

    def add_episode(
        self, series_id, season_number, episode_number, end_date=WATCHED_AT
    ):
        """Log a play of an episode for the user."""
        season_item, _ = Item.objects.get_or_create(
            media_id=series_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=season_number,
            defaults={"title": "Friends", "image": "https://image.url"},
        )
        season = Season.objects.filter(item=season_item, user=self.user).first()
        if season is None:
            tv_item, _ = Item.objects.get_or_create(
                media_id=series_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                defaults={"title": "Friends", "image": "https://image.url"},
            )
            # bulk_create skips the metadata lookups of TV and Season.save.
            (tv,) = TV.objects.bulk_create([TV(item=tv_item, user=self.user)])
            (season,) = Season.objects.bulk_create(
                [
                    Season(
                        item=season_item,
                        user=self.user,
                        related_tv=tv,
                        status=Status.IN_PROGRESS.value,
                    ),
                ],
            )
        episode_item, _ = Item.objects.get_or_create(
            media_id=series_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=season_number,
            episode_number=episode_number,
            defaults={"title": "Friends", "image": "https://image.url"},
        )
        (episode,) = Episode.objects.bulk_create(
            [Episode(item=episode_item, related_season=season, end_date=end_date)],
        )
        return episode

    def test_invalid_token_is_refused(self):
        """An unknown token answers 401."""
        url = reverse("silo_state", kwargs={"token": "wrong"})
        self.assertEqual(self.client.get(url, {"kind": "watched"}).status_code, 401)

    def test_bad_requests_answer_400(self):
        """Unknown kinds, pages and limits answer 400."""
        for query in (
            {},
            {"kind": "ratings"},
            {"kind": "watched", "page": "bogus"},
            {"kind": "watched", "page": "resume:1"},
            {"kind": "watched", "limit": "0"},
            {"kind": "watched", "limit": "5000"},
        ):
            response = self.client.get(self.url, query)
            self.assertEqual(response.status_code, 400, query)

    def test_watched_movies_count_plays_and_date_the_last(self):
        """A movie watched twice is one item with two plays and the last date."""
        later = datetime(2026, 12, 20, 21, 0, tzinfo=UTC)
        self.add_movie("603")
        self.add_movie("603", end_date=later)
        self.add_movie("604", status=Status.IN_PROGRESS.value, end_date=None)

        page = self.get(kind="watched")

        self.assertIsNone(page["next_page"])
        self.assertEqual(len(page["items"]), 1)
        item = page["items"][0]
        self.assertEqual(item["key"], "movie:tmdb:603")
        self.assertEqual(item["type"], "movie")
        self.assertEqual(item["ids"], {"tmdb": "603"})
        self.assertEqual(item["watched"]["play_count"], 2)
        self.assertEqual(item["watched"]["last_watched_at"], later.isoformat())

    def test_play_without_date_is_dated_when_logged(self):
        """Silo drops undated plays, so the logging time stands in."""
        movie = self.add_movie("603", end_date=None)

        item = self.get(kind="watched")["items"][0]

        self.assertEqual(
            item["watched"]["last_watched_at"], movie.created_at.isoformat()
        )

    def test_watched_episodes_name_series_and_numbers(self):
        """Episodes carry the series id and their numbers, not their own id."""
        self.add_episode("1668", 1, 2)

        item = self.get(kind="watched")["items"][0]

        self.assertEqual(item["key"], "episode:tmdb:1668:1:2")
        self.assertEqual(item["type"], "episode")
        self.assertEqual(item["series"], {"ids": {"tmdb": "1668"}})
        self.assertEqual((item["season"], item["episode"]), (1, 2))
        self.assertEqual(item["watched"]["play_count"], 1)

    def test_other_users_and_sources_are_left_out(self):
        """Only the token's user, and only TMDB/TVDB titles, are listed."""
        other_credentials = {"username": "other", "token": "t2"}
        other = get_user_model().objects.create_user(**other_credentials)
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="https://image.url",
        )
        Movie.objects.bulk_create(
            [Movie(item=item, user=other, status=Status.COMPLETED.value)],
        )
        manual = Item.objects.create(
            media_id="abc",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Home video",
            image="https://image.url",
        )
        Movie.objects.bulk_create(
            [Movie(item=manual, user=self.user, status=Status.COMPLETED.value)],
        )

        self.assertEqual(self.get(kind="watched")["items"], [])

    def test_pages_walk_movies_then_episodes(self):
        """Following next_page lists every title exactly once."""
        for media_id in ("601", "602", "603"):
            self.add_movie(media_id)
        for number in (1, 2):
            self.add_episode("1668", 1, number)

        keys = []
        page_token = None
        for _ in range(10):
            query = {"kind": "watched", "limit": "2"}
            if page_token:
                query["page"] = page_token
            page = self.get(**query)
            self.assertLessEqual(len(page["items"]), 2)
            keys += [item["key"] for item in page["items"]]
            page_token = page["next_page"]
            if not page_token:
                break

        self.assertEqual(
            keys,
            [
                "movie:tmdb:601",
                "movie:tmdb:602",
                "movie:tmdb:603",
                "episode:tmdb:1668:1:1",
                "episode:tmdb:1668:1:2",
            ],
        )

    def test_progress_lists_resume_points(self):
        """Resume points are listed with their percent and time."""
        at = datetime(2026, 12, 2, 18, 30, tzinfo=UTC)
        resume.record(
            self.user,
            media_type="episode",
            fraction=0.425,
            ids={"tvdb": "303821"},
            series_ids={"tmdb": "1668"},
            season=1,
            episode=2,
            title="Friends",
            at=at,
        )

        page = self.get(kind="progress")

        self.assertEqual(
            page["items"],
            [
                {
                    "key": "episode:tmdb:1668:1:2",
                    "type": "episode",
                    "title": "Friends",
                    "ids": {"tvdb": "303821"},
                    "series": {"ids": {"tmdb": "1668"}},
                    "season": 1,
                    "episode": 2,
                    "progress": {"percent": 42.5, "paused_at": at.isoformat()},
                },
            ],
        )
        self.assertIsNone(page["next_page"])

    def test_list_state_limit_spans_phases(self):
        """A page that ends exactly at the last movie points at the episodes."""
        self.add_movie("601")
        self.add_episode("1668", 1, 1)

        first = silo_state.list_state(self.user, "watched", limit=1)
        self.assertEqual(first["next_page"], "episode:0")
        second = silo_state.list_state(
            self.user, "watched", page=first["next_page"], limit=1
        )
        self.assertEqual([i["key"] for i in second["items"]], ["episode:tmdb:1668:1:1"])
        self.assertIsNone(second["next_page"])


class ResumePointTests(TestCase):
    """Tests for recording resume points."""

    def setUp(self):
        """Create a user."""
        credentials = {"username": "u", "token": "t"}
        self.user = get_user_model().objects.create_user(**credentials)

    def record(self, fraction, **overrides):
        """Record a movie resume point."""
        kwargs = {"media_type": MediaTypes.MOVIE.value, "ids": {"tmdb_id": "603"}}
        kwargs.update(overrides)
        resume.record(self.user, fraction=fraction, **kwargs)

    def test_records_and_updates_one_point_per_title(self):
        """The latest position replaces the earlier one."""
        self.record(0.2)
        self.record(0.5)

        point = ResumePoint.objects.get(user=self.user)
        self.assertEqual(point.key, "movie:tmdb:603")
        self.assertEqual(point.percent, 50)
        self.assertEqual(point.ids, {"tmdb": "603"})

    def test_finished_removes_and_start_keeps(self):
        """Near the end the point goes; a start at zero leaves it alone."""
        self.record(0.5)
        self.record(0)
        self.assertTrue(ResumePoint.objects.filter(user=self.user).exists())
        self.record(0.97)
        self.assertFalse(ResumePoint.objects.filter(user=self.user).exists())

    def test_without_ids_nothing_is_recorded(self):
        """A title without ids cannot be keyed."""
        self.record(0.5, ids={})
        self.assertFalse(ResumePoint.objects.exists())

    def test_episode_without_series_falls_back_to_own_id(self):
        """Plex sends only the episode's TVDB id."""
        resume.record(
            self.user,
            media_type=MediaTypes.TV.value,
            fraction=0.3,
            ids={"tvdb_id": "303821"},
            series_ids={"tmdb": None},
            season=1,
            episode=1,
        )
        self.assertEqual(ResumePoint.objects.get().key, "episode:tvdb:303821")


class SiloWebhookResumeTests(TestCase):
    """The Silo webhook keeps resume points and logs watched marks."""

    def setUp(self):
        """Create a user with a webhook token."""
        self.client = Client()
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("silo_webhook", kwargs={"token": "test-token"})

    def post(self, payload):
        """Post an event and return the answer."""
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def movie_event(self, event, event_id, **overrides):
        """Return a Silo movie event."""
        payload = {
            "event_id": event_id,
            "event": event,
            "completed": False,
            "occurred_at": "2026-12-29T21:00:00Z",
            "position_seconds": 1500,
            "duration_seconds": 6000,
            "media": {
                "type": "movie",
                "title": "The Matrix",
                "year": 1999,
                "ids": {"tmdb": "603"},
            },
        }
        payload.update(overrides)
        return payload

    def test_pause_records_and_finished_stop_clears(self):
        """A pause keeps the position; a finished stop removes it."""
        self.post(self.movie_event("pause", "p1"))
        point = ResumePoint.objects.get(user=self.user)
        self.assertEqual(point.percent, 25)
        self.assertEqual(point.updated_at, datetime(2026, 12, 29, 21, 0, tzinfo=UTC))

        self.post(self.movie_event("stop", "s1", completed=True, position_seconds=5900))
        self.assertFalse(ResumePoint.objects.filter(user=self.user).exists())

    def test_watched_mark_logs_a_play(self):
        """A watched mark logs a completed play at occurred_at."""
        self.assertEqual(
            self.post(self.movie_event("watched", "w1"))["status"],
            "applied",
        )
        movie = Movie.objects.get(user=self.user, item__media_id="603")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.end_date, datetime(2026, 12, 29, 21, 0, tzinfo=UTC))

    def test_watched_mark_after_scrobble_is_not_a_second_play(self):
        """The mark Silo sends for a scrobbled play does not log it twice."""
        self.post(self.movie_event("stop", "s1", completed=True))
        self.post(
            self.movie_event("watched", "w1", occurred_at="2026-12-29T21:02:00Z"),
        )
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
