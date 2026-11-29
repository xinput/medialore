import datetime as dt
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app.discover import personal
from app.discover.personal import Seed
from app.models import (
    TV,
    Anime,
    AnimeSeries,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers import anime_mappings, tmdb
from app.providers.services import ProviderAPIError
from users.models import User

NOW = timezone.now()


def _rec(media_type, media_id, title=None):
    return {
        "source": "tmdb",
        "media_type": media_type,
        "media_id": media_id,
        "title": title or f"{media_type}-{media_id}",
        "image": "https://example.com/x.jpg",
    }


def _payload(recs):
    return {"related": {"recommendations": recs}}


class PersonalTestBase(TestCase):
    """Fixture helpers that create media rows without provider calls."""

    def setUp(self):
        """Reset cache and create a user."""
        cache.clear()
        self.user = User.objects.create_user(username="u", password="p")  # noqa: S106

    def _item(self, media_id, media_type, source="tmdb", season_number=None, **kw):
        return Item.objects.create(
            media_id=str(media_id),
            source=source,
            media_type=media_type,
            title=kw.pop("title", f"{media_type}-{media_id}"),
            season_number=season_number,
            **kw,
        )

    def _media(self, model, item, *, score=None, status=Status.PLANNING, days=0, **kw):
        (obj,) = model.objects.bulk_create(
            [model(item=item, user=self.user, score=score, status=status, **kw)],
        )
        when = NOW - dt.timedelta(days=days)
        dates = {"created_at": when}
        if any(f.name == "progressed_at" for f in model._meta.concrete_fields):
            dates["progressed_at"] = when
        model.objects.filter(pk=obj.pk).update(**dates)
        return obj

    def movie(self, media_id, **kw):
        """Track a TMDB movie; days is how long ago it progressed."""
        item = self._item(media_id, MediaTypes.MOVIE.value, title=f"M{media_id}")
        return self._media(Movie, item, **kw)

    def tv(self, media_id, *, season_score=None, days=0, **kw):
        """Track a TMDB show with one watched season."""
        item = self._item(media_id, MediaTypes.TV.value, title=f"T{media_id}")
        tv = self._media(TV, item, days=days, **kw)
        season_item = self._item(
            media_id, MediaTypes.SEASON.value, season_number=1, title=f"T{media_id}"
        )
        season = self._media(
            Season, season_item, score=season_score, days=days, related_tv=tv
        )
        episode_item = self._item(
            media_id,
            MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title=f"T{media_id}",
        )
        Episode.objects.bulk_create(
            [
                Episode(
                    item=episode_item,
                    related_season=season,
                    end_date=NOW - dt.timedelta(days=days),
                ),
            ],
        )
        return tv


class SeedTests(PersonalTestBase):
    """Tests for seed selection."""

    def test_seed_by_movie_score(self):
        """A movie scored 8 or more is a seed; lower scores are not."""
        self.movie(1, score=8)
        self.movie(2, score=7.9)
        self.assertEqual(
            personal.seeds(self.user),
            [Seed(media_type="movie", media_id="1", title="M1")],
        )

    def test_seed_by_season_score_uses_show(self):
        """A season scored 8 or more makes its show the seed."""
        self.tv(50, season_score=9)
        self.tv(51, season_score=5)
        self.assertEqual(
            personal.seeds(self.user),
            [Seed(media_type="tv", media_id="50", title="T50")],
        )

    def test_seed_topup_with_completed(self):
        """Scored seeds come first, then completed entries by recency."""
        self.movie(1, score=9, days=10)
        self.tv(2, score=8, days=1)
        self.movie(3, status=Status.COMPLETED, days=5)
        self.movie(4, status=Status.COMPLETED, days=2)
        self.movie(5, status=Status.IN_PROGRESS, days=0)
        self.assertEqual(
            [(s.media_type, s.media_id) for s in personal.seeds(self.user)],
            [("tv", "2"), ("movie", "1"), ("movie", "4"), ("movie", "3")],
        )

    def test_seed_excludes_tvdb_and_mal(self):
        """Anime tracked under TVDB or MAL is never a seed."""
        series_item = self._item(
            901, MediaTypes.ANIME_SERIES.value, source=Sources.TVDB.value
        )
        self._media(AnimeSeries, series_item, score=10, status=Status.COMPLETED)
        anime_item = self._item(437, MediaTypes.ANIME.value, source=Sources.MAL.value)
        self._media(Anime, anime_item, score=10, status=Status.COMPLETED)
        self.assertEqual(personal.seeds(self.user), [])

    def test_seed_limit_5_distinct(self):
        """At most five seeds, each title once even with repeats."""
        first = self.movie(1, score=9, status=Status.COMPLETED, days=0)
        self._media(Movie, first.item, score=9, status=Status.COMPLETED, days=1)
        for media_id in range(2, 9):
            self.movie(media_id, score=9, days=media_id)
        seeds = personal.seeds(self.user)
        self.assertEqual(
            [s.media_id for s in seeds],
            ["1", "2", "3", "4", "5"],
        )


class RecommendationTests(PersonalTestBase):
    """Tests for the because-you-watched and picked-for-you rows."""

    def test_byw_excludes_tracked_including_anime_mapped(self):
        """Tracked titles are dropped, also when tracked under a TVDB key."""
        self.movie(7)
        series_item = self._item(
            901, MediaTypes.ANIME_SERIES.value, source=Sources.TVDB.value
        )
        self._media(AnimeSeries, series_item)
        recs = [_rec("movie", 7), _rec("tv", 100), _rec("tv", 300)]
        mapping = {
            "tmdb_show:100:s1": {"tvdb_show:901:s1": {}},
            "tmdb_show:300:s1": {"tvdb_show:777:s1": {}},
        }
        seed = Seed(media_type="movie", media_id="1", title="M1")
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value=mapping),
            patch.object(tmdb, "movie", return_value=_payload(recs)) as movie,
        ):
            row = personal.because_you_watched(self.user, seed)
        movie.assert_called_once_with("1")
        self.assertEqual([(r["media_type"], r["media_id"]) for r in row], [("tv", 300)])
        self.assertEqual(row[0]["reason"], ["M1"])

    def test_byw_excludes_mapped_title_tracked_under_tmdb_key(self):
        """A mapped anime tracked under its TMDB key is still dropped."""
        self.user.anime_enabled = True
        self._media(TV, self._item(300, MediaTypes.TV.value))
        recs = [_rec("tv", 300), _rec("tv", 400)]
        mapping = {
            "tmdb_show:300:s1": {"tvdb_show:777:s1": {}},
            "tmdb_show:400:s1": {"tvdb_show:888:s1": {}},
        }
        seed = Seed(media_type="movie", media_id="1", title="M1")
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value=mapping),
            patch.object(tmdb, "movie", return_value=_payload(recs)),
        ):
            row = personal.because_you_watched(self.user, seed)
        self.assertEqual([r["media_id"] for r in row], [400])

    def test_byw_keeps_first_20(self):
        """At most 20 recommendations are returned."""
        recs = [_rec("tv", i) for i in range(30)]
        seed = Seed(media_type="tv", media_id="1", title="T1")
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value={}),
            patch.object(tmdb, "tv", return_value=_payload(recs)),
        ):
            row = personal.because_you_watched(self.user, seed)
        self.assertEqual([r["media_id"] for r in row], list(range(20)))

    def test_byw_mapping_outage_fetches_once(self):
        """A mapping outage costs one fetch attempt for the whole row."""
        recs = [_rec("tv", i) for i in range(20)]
        seed = Seed(media_type="tv", media_id="1", title="T1")
        with (
            patch.object(
                anime_mappings, "fetch_mapping_data", side_effect=RuntimeError("x")
            ) as fetch,
            patch.object(tmdb, "tv", return_value=_payload(recs)),
            self.assertLogs("app.discover.anime", level="WARNING"),
        ):
            row = personal.because_you_watched(self.user, seed)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len(row), 20)

    def test_byw_seed_404_returns_empty(self):
        """A provider error for the seed gives an empty row and a log."""
        seed = Seed(media_type="movie", media_id="404", title="Gone")
        error = ProviderAPIError(Sources.TMDB.value, Exception("404"))
        with (
            patch.object(tmdb, "movie", side_effect=error),
            self.assertLogs("app.discover.personal", level="WARNING"),
        ):
            self.assertEqual(personal.because_you_watched(self.user, seed), [])

    def test_picked_scores_by_seed_count_then_position(self):
        """Candidates rank by seed count, then by best list position."""
        self.movie(99)
        seeds = [
            Seed(media_type="movie", media_id="1", title="A"),
            Seed(media_type="tv", media_id="2", title="B"),
            Seed(media_type="movie", media_id="3", title="C"),
        ]
        payloads = {
            "1": [_rec("movie", 10), _rec("movie", 11), _rec("movie", 99)],
            "2": [_rec("movie", 12), _rec("movie", 11), _rec("movie", 10)],
            "3": [_rec("movie", 13), _rec("movie", 10)],
        }

        def fetch(media_id):
            return _payload(payloads[media_id])

        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value={}),
            patch.object(tmdb, "movie", side_effect=fetch),
            patch.object(tmdb, "tv", side_effect=fetch),
        ):
            row = personal.picked_for_you(self.user, seeds)
        self.assertEqual([r["media_id"] for r in row], [10, 11, 12, 13])
        self.assertEqual(row[0]["reason"], ["A", "B"])
        self.assertEqual(row[1]["reason"], ["A", "B"])
        self.assertEqual(row[2]["reason"], ["B"])

    def test_picked_skips_failing_seed(self):
        """A seed whose provider call fails is skipped."""
        seeds = [
            Seed(media_type="movie", media_id="1", title="A"),
            Seed(media_type="movie", media_id="2", title="B"),
        ]

        def fetch(media_id):
            if media_id == "1":
                raise ProviderAPIError(Sources.TMDB.value, Exception("500"))
            return _payload([_rec("movie", 20)])

        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value={}),
            patch.object(tmdb, "movie", side_effect=fetch),
            self.assertLogs("app.discover.personal", level="WARNING"),
        ):
            row = personal.picked_for_you(self.user, seeds)
        self.assertEqual([(r["media_id"], r["reason"]) for r in row], [(20, ["B"])])


class TrackedKeysTests(PersonalTestBase):
    """Tests for the tracked set."""

    def test_tracked_keys_covers_all_sources(self):
        """Every tracked entry is keyed by (source, media_type, media_id)."""
        self.movie(7, status=Status.DROPPED)
        series_item = self._item(
            901, MediaTypes.ANIME_SERIES.value, source=Sources.TVDB.value
        )
        self._media(AnimeSeries, series_item, status=Status.PLANNING)
        keys = personal.tracked_keys(self.user)
        self.assertEqual(keys[("tmdb", "movie", "7")], Status.DROPPED)
        self.assertEqual(keys[("tvdb", "animeseries", "901")], Status.PLANNING)
        other = User.objects.create_user(username="o", password="p")  # noqa: S106
        self.assertEqual(personal.tracked_keys(other), {})

    def test_tracked_keys_most_recent_entry_wins(self):
        """With several entries for one title, the newest entry's status wins."""
        item = self._item(7, MediaTypes.MOVIE.value)
        other = self._item(8, MediaTypes.MOVIE.value)
        # Insert newest first for one title and oldest first for the other,
        # so neither primary-key nor insertion order can decide the result.
        # The newest statuses sort first alphabetically, so a result ordered
        # by column values would pick the older entry.
        self._media(Movie, item, status=Status.COMPLETED, days=1)
        self._media(Movie, item, status=Status.PLANNING, days=30)
        self._media(Movie, other, status=Status.PLANNING, days=30)
        self._media(Movie, other, status=Status.DROPPED, days=1)
        keys = personal.tracked_keys(self.user)
        self.assertEqual(keys[("tmdb", "movie", "7")], Status.COMPLETED)
        self.assertEqual(keys[("tmdb", "movie", "8")], Status.DROPPED)
