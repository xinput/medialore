"""Tests for Wrapped highlights: shows, movies, games, streaks, clock, ratings."""

import datetime as dt
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from app.models import (
    TV,
    Book,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.wrapped import highlights
from app.wrapped.activities import Activity
from app.wrapped.build import build_year

BERLIN = ZoneInfo("Europe/Berlin")
_ids = iter(range(1, 100000))


def local(*args):
    """Return an aware datetime in the test's server timezone."""
    return dt.datetime(*args, tzinfo=BERLIN)


class FakeItem:
    """Hashable stand-in for an Item."""

    def __init__(self, **fields):
        """Store the given fields as attributes."""
        self.__dict__.update(fields)


def fake(title="T", media_type="tv"):
    """Return a stand-in item."""
    return FakeItem(title=title, image="img", media_type=media_type)


def act(kind="episode", at=None, *, it=None, parent=None, **fields):
    """Build an Activity without the database."""
    values = {
        "minutes": None,
        "units": 1,
        "timed": True,
        "media_type": kind,
        "media_pk": next(_ids),
        "finished": False,
    }
    values.update(fields)
    return Activity(
        kind=kind,
        at=at or local(2026, 3, 1, 20),
        item=it or fake("Ep", "episode"),
        parent_item=parent,
        **values,
    )


def eps(show, days, month=3, count=1, minutes=40):
    """Return ``count`` episode activities of ``show`` on each day."""
    return [
        act(
            "episode", local(2026, month, day, 18 + i % 4), parent=show, minutes=minutes
        )
        for day in days
        for i in range(count)
    ]


class PatchedDbMixin:
    """Block network hooks of Item and metadata."""

    def setUp(self):
        """Create a user and block network."""
        self.user = get_user_model().objects.create_user(username="h")
        patch("app.providers.services.get_media_metadata").start().return_value = {
            "max_progress": None,
        }
        patch("app.models.items.Item.fetch_releases").start()
        self.addCleanup(patch.stopall)
        self.n = 0

    def item(self, media_type, **fields):
        """Create a manual Item."""
        self.n += 1
        fields.setdefault("title", f"{media_type}{self.n}")
        return Item.objects.create(
            media_id=str(self.n),
            source=Sources.MANUAL.value,
            media_type=media_type,
            **fields,
        )


@override_settings(TIME_ZONE="Europe/Berlin")
class TopShowsTests(PatchedDbMixin, TestCase):
    """top_shows() and its facts."""

    def _show(self, title="S"):
        tv_item = self.item(MediaTypes.TV.value, title=title)
        tv = TV(user=self.user, item=tv_item, status=Status.IN_PROGRESS.value)
        TV.save_base(tv)
        season_item = Item.objects.create(
            media_id=tv_item.media_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title=title,
            season_number=1,
        )
        season = Season(
            user=self.user,
            item=season_item,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        Season.save_base(season)
        return tv_item, season

    def _watch(self, season, at):
        self.n += 1
        ep_item = Item.objects.create(
            media_id=str(self.n),
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="e",
            season_number=1,
            episode_number=self.n,
        )
        Episode.objects.bulk_create(
            [Episode(item=ep_item, related_season=season, end_date=at)],
        )

    def _fact(self, acts, show):
        result = highlights.top_shows(acts, self.user)
        return next(r for r in result if r["title"] == show.title)["fact"]

    def test_ranking_limit_and_fields(self):
        """Top 5 by episodes then minutes; facts only on the first 3."""
        shows = [self.item(MediaTypes.TV.value, title=f"S{i}") for i in range(7)]
        acts = []
        for i, show in enumerate(shows):
            acts += eps(show, range(1, 8 - i), minutes=30)
        result = highlights.top_shows(acts, self.user)
        self.assertEqual([r["title"] for r in result], ["S0", "S1", "S2", "S3", "S4"])
        self.assertEqual(result[0]["episodes"], 7)
        self.assertEqual(result[0]["minutes"], 210)
        self.assertEqual(result[0]["image"], shows[0].image)
        self.assertEqual(result[0]["item_id"], shows[0].pk)
        self.assertTrue(all("fact" in r for r in result[:3]))
        self.assertTrue(all("fact" not in r for r in result[3:]))

    def test_binge_beats_streak(self):
        """Five episodes in a day beats a six-day streak."""
        show = self.item(MediaTypes.TV.value, title="B")
        acts = eps(show, [10], count=5) + eps(show, [1, 2, 3, 4, 5])
        fact = self._fact(acts, show)
        self.assertEqual(fact["kind"], "binge")
        self.assertEqual(fact["value"], 5)
        self.assertEqual(fact["date"], "2026-03-10")

    def test_streak_beats_started(self):
        """A four-day streak beats a started-in-year show."""
        show, season = self._show("St")
        self._watch(season, local(2026, 3, 1, 20))
        acts = eps(show, [1, 2, 3, 4])
        fact = self._fact(acts, show)
        self.assertEqual(fact, {"kind": "streak", "value": 4})

    def test_started_after_january(self):
        """First-ever episode in March gives a started fact."""
        show, season = self._show("St")
        self._watch(season, local(2026, 3, 5, 20))
        fact = self._fact(eps(show, [5, 9]), show)
        self.assertEqual(fact, {"kind": "started", "value": 2, "month": 3})

    def test_not_started_in_january(self):
        """January first watch falls back to total."""
        show, season = self._show("Jan")
        self._watch(season, local(2026, 1, 5, 20))
        fact = self._fact(eps(show, [5, 9], month=1), show)
        self.assertEqual(fact, {"kind": "total", "value": 2})

    def test_not_started_when_watched_before_year(self):
        """An earlier-year watch means the show was not started this year."""
        show, season = self._show("Old")
        self._watch(season, local(2025, 6, 5, 20))
        self._watch(season, local(2026, 3, 5, 20))
        fact = self._fact(eps(show, [5, 9]), show)
        self.assertEqual(fact["kind"], "total")

    def test_streak_across_month_end(self):
        """Days 30 Mar, 31 Mar, 1 Apr, 2 Apr form a four-day streak."""
        show = self.item(MediaTypes.TV.value, title="M")
        acts = eps(show, [30, 31], month=3) + eps(show, [1, 2], month=4)
        self.assertEqual(self._fact(acts, show), {"kind": "streak", "value": 4})


class TopMoviesTests(PatchedDbMixin, TestCase):
    """top_movies()."""

    def _movie(self, title, score=None, ats=None):
        it = self.item(MediaTypes.MOVIE.value, title=title)
        acts = []
        ats = ats or (local(2026, 2, 1, 20),)
        for at in ats:
            row = Movie.objects.create(
                user=self.user,
                item=it,
                status=Status.COMPLETED.value,
                end_date=at,
                score=score,
            )
            acts.append(
                act("movie", at, it=it, media_pk=row.pk, media_type="movie"),
            )
        return acts

    def test_order_rewatches_score(self):
        """Watches desc, score desc (None last), title."""
        acts = (
            self._movie("Zed", 5)
            + self._movie("Alpha", None)
            + self._movie("Beta", 9)
            + self._movie(
                "Twice",
                7,
                ats=(local(2026, 1, 1, 20), local(2026, 4, 1, 20)),
            )
        )
        result = highlights.top_movies(acts)
        self.assertEqual(
            [r["title"] for r in result],
            ["Twice", "Beta", "Zed", "Alpha"],
        )
        self.assertEqual(result[0]["watches"], 2)
        self.assertEqual(result[0]["rewatches"], 1)
        self.assertEqual(result[1]["rewatches"], 0)
        self.assertEqual(result[0]["score"], 7.0)
        self.assertIsNone(result[3]["score"])

    def test_limit_five(self):
        """Only five movies are returned."""
        acts = []
        for i in range(7):
            acts += self._movie(f"M{i}")
        self.assertEqual(len(highlights.top_movies(acts)), 5)

    def test_no_movies(self):
        """No movie activity gives an empty list."""
        self.assertEqual(highlights.top_movies([]), [])


class GamesBooksTests(SimpleTestCase):
    """games_books()."""

    def test_none_without_games_or_books(self):
        """No game or book activity gives None."""
        self.assertIsNone(highlights.games_books([act("movie")]))

    def test_totals(self):
        """Top game by minutes, books finished, pages."""
        a, b = fake("A", "game"), fake("B", "game")
        book = fake("Bk", "book")
        acts = [
            act("game", it=a, minutes=60, media_pk=1),
            act("game", it=a, minutes=30, media_pk=1),
            act("game", it=b, minutes=50, media_pk=2),
            act("game", it=b, minutes=None, units=0, finished=True, media_pk=2),
            act("book", it=book, units=120, media_pk=3),
            act("book", it=book, units=0, finished=True, media_pk=3),
            act("book", it=book, units=0, finished=True, media_pk=4),
        ]
        self.assertEqual(
            highlights.games_books(acts),
            {
                "top_game": {"title": "A", "image": "img", "minutes": 90},
                "games": 2,
                "books_finished": 2,
                "pages": 120,
            },
        )

    def test_books_only(self):
        """Books without games give top_game None."""
        acts = [act("book", units=0, finished=True)]
        result = highlights.games_books(acts)
        self.assertIsNone(result["top_game"])
        self.assertEqual(result["games"], 0)


class BingeStreakClockTests(SimpleTestCase):
    """binge_day(), streak() and clock()."""

    def test_binge_day(self):
        """Most episodes on one local day, at least three."""
        show = fake()
        acts = eps(show, [3], count=3) + eps(show, [4], count=2)
        self.assertEqual(
            highlights.binge_day(acts),
            {"date": "2026-03-03", "episodes": 3},
        )
        self.assertIsNone(highlights.binge_day(eps(show, [3], count=2)))

    def test_streak_counts_markers_across_month_end(self):
        """Any activity day counts, finish markers too, over a month end."""
        acts = [
            act("movie", local(2026, 3, 31, 20)),
            act("game", local(2026, 4, 1, 20), units=0, finished=True),
            act("book", local(2026, 4, 2, 20)),
            act("movie", local(2026, 4, 10, 20)),
        ]
        self.assertEqual(
            highlights.streak(acts, dt.date(2026, 12, 31)),
            {"days": 3},
        )

    def test_streak_needs_two_days(self):
        """A single active day shows nothing."""
        self.assertIsNone(highlights.streak([act("movie")], dt.date(2026, 12, 31)))
        self.assertIsNone(highlights.streak([], dt.date(2026, 12, 31)))

    def test_clock(self):
        """24 hourly counts, peak hour and late share."""
        acts = [act("movie", local(2026, 3, d, 21)) for d in range(1, 21)]
        acts += [act("movie", local(2026, 4, d, 14)) for d in range(1, 8)]
        acts += [act("movie", local(2026, 5, d, 2)) for d in range(1, 4)]
        result = highlights.clock(acts)
        self.assertEqual(len(result["hours"]), 24)
        self.assertEqual(result["hours"][21], 20)
        self.assertEqual(result["peak_hour"], 21)
        self.assertAlmostEqual(result["late_share"], 23 / 30)

    def test_clock_ignores_untimed_and_markers(self):
        """Untimed activities and finish markers do not count."""
        acts = [act("movie", local(2026, 3, d % 28 + 1, 21)) for d in range(29)]
        acts += [act("movie", local(2026, 4, 1, 0), timed=False)]
        acts += [act("game", local(2026, 4, 2, 9), finished=True, units=0)]
        self.assertIsNone(highlights.clock(acts))
        acts.append(act("movie", local(2026, 4, 3, 9)))
        result = highlights.clock(acts)
        self.assertEqual(sum(result["hours"]), 30)
        self.assertEqual(result["hours"][0], 0)

    def test_clock_hidden_at_29(self):
        """Fewer than 30 timed activities hides the clock."""
        acts = [act("movie") for _ in range(29)]
        self.assertIsNone(highlights.clock(acts))


@override_settings(TIME_ZONE="Europe/Berlin")
class TopRatedTests(PatchedDbMixin, TestCase):
    """top_rated()."""

    def test_scored_with_activity_only(self):
        """Rows without a score or without year activity are excluded."""
        movie_item = self.item(MediaTypes.MOVIE.value, title="Film")
        movie = Movie.objects.create(
            user=self.user,
            item=movie_item,
            score=8,
            end_date=local(2026, 2, 1, 20),
        )
        Movie.objects.create(
            user=self.user,
            item=self.item(MediaTypes.MOVIE.value, title="Old"),
            score=10,
            end_date=local(2025, 2, 1, 20),
        )
        unscored = Movie.objects.create(
            user=self.user,
            item=self.item(MediaTypes.MOVIE.value, title="Unscored"),
            end_date=local(2026, 2, 2, 20),
        )
        game_item = self.item(MediaTypes.GAME.value, title="Game")
        game = Game.objects.create(user=self.user, item=game_item, score=9)
        book_item = self.item(MediaTypes.BOOK.value, title="Book")
        book = Book.objects.create(user=self.user, item=book_item, score=8)

        tv_item = self.item(MediaTypes.TV.value, title="Show")
        tv = TV(user=self.user, item=tv_item, score=7.5)
        TV.save_base(tv)

        acts = [
            act("movie", it=movie_item, media_pk=movie.pk),
            act("movie", it=movie_item, media_pk=movie.pk),
            act("movie", it=unscored.item, media_pk=unscored.pk),
            act("game", it=game_item, media_pk=game.pk),
            act("book", it=book_item, media_pk=book.pk, finished=True, units=0),
            act("episode", parent=tv_item),
            act("episode", parent=tv_item),
        ]
        result = highlights.top_rated(self.user, acts)
        self.assertEqual(
            [(r["title"], r["score"]) for r in result],
            [("Game", 9.0), ("Book", 8.0), ("Film", 8.0), ("Show", 7.5)],
        )
        self.assertEqual(result[0]["media_type"], "game")
        self.assertEqual(result[3]["media_type"], "tv")

    def test_empty(self):
        """No activities give an empty list."""
        self.assertEqual(highlights.top_rated(self.user, []), [])


class SummaryTests(SimpleTestCase):
    """summary()."""

    def test_picks_tops(self):
        """Top of each list, tolerating None."""
        data = {
            "hours": {"minutes": 600},
            "genres": {"top": [{"name": "Drama", "share": 0.5}]},
            "top_shows": [{"title": "S"}],
            "top_movies": [{"title": "M"}],
            "games_books": {"top_game": {"title": "G"}},
        }
        self.assertEqual(
            highlights.summary(data),
            {
                "minutes": 600,
                "top_genre": "Drama",
                "top_show": "S",
                "top_movie": "M",
                "top_game": "G",
            },
        )

    def test_tolerates_none(self):
        """Missing data gives None values."""
        data = {
            "hours": None,
            "genres": None,
            "top_shows": [],
            "top_movies": [],
            "games_books": None,
        }
        self.assertEqual(
            highlights.summary(data),
            dict.fromkeys(
                ("minutes", "top_genre", "top_show", "top_movie", "top_game"),
            ),
        )


@override_settings(TIME_ZONE="Europe/Berlin")
class BuildKeysTests(PatchedDbMixin, TestCase):
    """build_year() carries the highlight keys."""

    def test_keys(self):
        """New keys exist; summary reflects the data."""
        it = self.item(MediaTypes.MOVIE.value, title="Film", runtime_minutes=100)
        Movie.objects.create(
            user=self.user,
            item=it,
            status=Status.COMPLETED.value,
            end_date=local(2026, 2, 1, 20),
            score=8,
        )
        data = build_year(self.user, 2026, now=local(2026, 6, 1, 12))
        for key in (
            "top_shows",
            "top_movies",
            "games_books",
            "binge_day",
            "streak",
            "clock",
            "top_rated",
            "summary",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["top_movies"][0]["title"], "Film")
        self.assertEqual(data["top_rated"][0]["title"], "Film")
        self.assertEqual(data["summary"]["top_movie"], "Film")
        self.assertEqual(data["summary"]["minutes"], 100)
        self.assertIsNone(data["games_books"])
