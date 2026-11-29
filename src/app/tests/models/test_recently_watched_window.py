"""Characterization tests for the Home "Recently watched" window.

get_recently_watched pages the same list recently_watched_entries builds
(that full path still backs the Timeline page), so every window it returns
must match a slice of recently_watched_entries: same entries, same order,
same rewatch flags and annotations, same total.
"""

import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db.models.signals import post_init
from django.test import TestCase
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    BasicMedia,
    Book,
    Comic,
    Episode,
    Game,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.views.dashboard import DASHBOARD_EXCLUDED_MEDIA_TYPES
from events.models import Event

BASE = timezone.now().replace(microsecond=0) - dt.timedelta(days=400)


def at(days, hours=0):
    """Return a fixed point in time, `days` days after BASE."""
    return BASE + dt.timedelta(days=days, hours=hours)


def signature(entry):
    """Return everything a recently-watched card reads, as comparable data."""
    episode = getattr(entry, "_episode", None)
    next_event = entry.next_event
    return (
        type(entry).__name__,
        type(getattr(entry, "_media", entry)).__name__,
        entry.pk,
        entry.item_id,
        entry.item.title,
        episode.pk if episode is not None else None,
        episode.item_id if episode is not None else None,
        getattr(entry, "is_rewatching", None),
        entry.max_progress,
        next_event.pk if next_event is not None else None,
        entry.repeats,
        entry.end_date,
        entry.progressed_at,
        entry.progress,
        entry.status,
        entry.last_watched_episode_number if episode is not None else None,
    )


class RecentlyWatchedWindowTests(TestCase):
    """get_recently_watched equals a slice of recently_watched_entries."""

    @classmethod
    def setUpTestData(cls):
        """Seed a varied library, bypassing save() hooks that hit providers."""
        user_model = get_user_model()
        cls.user = user_model.objects.create_user(username="viewer")
        cls.other = user_model.objects.create_user(username="other")
        cls.user.comic_enabled = False
        cls.user.save(update_fields=["comic_enabled"])

        cls._seed_tv(cls.user)
        cls._seed_anime_hierarchy(cls.user)
        cls._seed_flat_media(cls.user)
        # Another user's history must never leak into the viewer's list.
        cls._seed_flat_media(cls.other, title_prefix="Other ")

        Event.objects.bulk_create(
            [
                Event(
                    item=Item.objects.get(title="Movie Alpha", media_type="movie"),
                    content_number=None,
                    datetime=timezone.now() + dt.timedelta(days=5),
                ),
                Event(
                    item=Item.objects.get(
                        media_type=MediaTypes.SEASON.value,
                        media_id="100",
                        season_number=1,
                    ),
                    content_number=9,
                    datetime=timezone.now() + dt.timedelta(days=3),
                ),
                Event(
                    item=Item.objects.get(
                        media_type=MediaTypes.SEASON.value,
                        media_id="100",
                        season_number=1,
                    ),
                    content_number=6,
                    datetime=at(1),
                ),
                Event(
                    item=Item.objects.get(title="Anime Flat", media_type="anime"),
                    content_number=12,
                    datetime=at(2),
                ),
            ],
        )

    @staticmethod
    def _item(media_type, media_id, title, season=None, episode=None):
        return Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=media_type,
            title=title,
            image="http://example.com/i.jpg",
            season_number=season,
            episode_number=episode,
        )

    @classmethod
    def _season(cls, series, number, status):
        """Create season `number` of `series` for the series' user."""
        if isinstance(series, TV):
            season_model, parent_field = Season, "related_tv"
        else:
            season_model, parent_field = AnimeSeason, "related_series"
        item = cls._item(
            season_model._meta.model_name,
            series.item.media_id,
            series.item.title,
            season=number,
        )
        (season,) = season_model.objects.bulk_create(
            [
                season_model(
                    item=item,
                    user=series.user,
                    status=status,
                    **{parent_field: series},
                ),
            ],
        )
        return season

    @classmethod
    def _episodes(cls, episode_model, season, plays):
        """Create one Episode row per (episode_number, end_date) play."""
        media_type = (
            MediaTypes.EPISODE.value
            if episode_model is Episode
            else MediaTypes.ANIME_EPISODE.value
        )
        rows = []
        for number, end_date in plays:
            item, _ = Item.objects.get_or_create(
                media_id=season.item.media_id,
                source=Sources.TMDB.value,
                media_type=media_type,
                season_number=season.item.season_number,
                episode_number=number,
                defaults={"title": season.item.title, "image": "http://e.com/e.jpg"},
            )
            rows.append(
                episode_model(item=item, related_season=season, end_date=end_date),
            )
        return episode_model.objects.bulk_create(rows)

    @classmethod
    def _seed_tv(cls, user):
        show_a = TV.objects.bulk_create(
            [
                TV(
                    item=cls._item(MediaTypes.TV.value, "100", "Show A"),
                    user=user,
                    status=Status.IN_PROGRESS.value,
                ),
            ],
        )[0]
        # Completed season: a rewatch of E2, a tie between E3/E4, an
        # episode row with no end_date (never shown, still counts for
        # progress).
        s1 = cls._season(show_a, 1, Status.COMPLETED.value)
        cls._episodes(
            Episode,
            s1,
            [
                (1, at(10)),
                (2, at(11)),
                (3, at(12)),
                (4, at(12)),
                (2, at(50)),
                (5, None),
                (6, at(60)),
            ],
        )
        # In-progress season of the same show with plays tying season 1's
        # timestamps (same title, so only the stable order separates them).
        s2 = cls._season(show_a, 2, Status.IN_PROGRESS.value)
        cls._episodes(Episode, s2, [(1, at(12)), (2, at(60)), (3, at(61))])
        # Specials season (shown unless hide_specials).
        s0 = cls._season(show_a, 0, Status.IN_PROGRESS.value)
        cls._episodes(Episode, s0, [(1, at(70)), (2, at(30))])

        show_b = TV.objects.bulk_create(
            [
                TV(
                    item=cls._item(MediaTypes.TV.value, "200", "show b"),
                    user=user,
                    status=Status.IN_PROGRESS.value,
                ),
            ],
        )[0]
        # In-progress season whose latest play is episode 0: progress is 0,
        # so the whole season drops out despite having watched episodes.
        zero = cls._season(show_b, 1, Status.IN_PROGRESS.value)
        cls._episodes(Episode, zero, [(0, at(80)), (3, at(20))])
        # Season with only unwatched episode rows.
        unwatched = cls._season(show_b, 2, Status.PLANNING.value)
        cls._episodes(Episode, unwatched, [(1, None)])
        # Completed season, ties on title with Movie "Show B" further down.
        s3 = cls._season(show_b, 3, Status.COMPLETED.value)
        cls._episodes(Episode, s3, [(1, at(40)), (2, at(40)), (3, at(41))])

    @classmethod
    def _seed_anime_hierarchy(cls, user):
        series = AnimeSeries.objects.bulk_create(
            [
                AnimeSeries(
                    item=cls._item(MediaTypes.ANIME_SERIES.value, "300", "Anime S"),
                    user=user,
                    status=Status.IN_PROGRESS.value,
                ),
            ],
        )[0]
        season = cls._season(series, 1, Status.IN_PROGRESS.value)
        cls._episodes(
            AnimeEpisode,
            season,
            [(1, at(5)), (2, at(6)), (1, at(65)), (3, at(60))],
        )

    @classmethod
    def _seed_flat_media(cls, user, title_prefix=""):
        def media(model, media_type, media_id, title, rows):
            item, _ = Item.objects.get_or_create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=media_type,
                defaults={
                    "title": f"{title_prefix}{title}",
                    "image": "http://e.com/m.jpg",
                },
            )
            created = model.objects.bulk_create(
                [
                    model(item=item, user=user, progress=progress, status=status)
                    for progress, status, *_ in rows
                ],
            )
            for instance, (_p, _s, end_date, progressed_at, created_at) in zip(
                created,
                rows,
                strict=True,
            ):
                model.objects.filter(pk=instance.pk).update(
                    end_date=end_date,
                    progressed_at=progressed_at,
                    created_at=created_at,
                )

        done = Status.COMPLETED.value
        # Rewatched movie: two rows, newest end_date wins.
        media(
            Movie,
            "movie",
            "m1",
            "Movie Alpha",
            [(1, done, at(20), at(20), at(20)), (1, done, at(55), at(55), at(55))],
        )
        # Planned rewatch: newest row (no end_date sorts first) has
        # progress 0, so the movie drops out despite an older watch.
        media(
            Movie,
            "movie",
            "m2",
            "Movie Beta",
            [
                (1, done, at(58), at(58), at(58)),
                (0, Status.PLANNING.value, None, at(90), at(90)),
            ],
        )
        # No end_date: falls back to progressed_at.
        media(
            Movie,
            "movie",
            "m3",
            "Movie Gamma",
            [(1, Status.IN_PROGRESS.value, None, at(61), at(1))],
        )
        # Exact timestamp ties, title decides (case-insensitively).
        media(Movie, "movie", "m4", "alpha tie", [(1, done, at(41), at(41), at(41))])
        media(Movie, "movie", "m5", "Show B", [(1, done, at(40), at(40), at(40))])
        media(Movie, "movie", "m6", "Zed", [(1, done, at(40), at(40), at(40))])
        media(
            Movie,
            "movie",
            "m7",
            "Never",
            [(0, Status.PLANNING.value, None, at(95), at(95))],
        )
        media(
            Anime,
            "anime",
            "a1",
            "Anime Flat",
            [(7, Status.IN_PROGRESS.value, None, at(62), at(3))],
        )
        media(
            Anime,
            "anime",
            "a2",
            "Anime Zero",
            [(0, Status.PLANNING.value, None, at(99), at(99))],
        )
        media(Manga, "manga", "g1", "Manga One", [(30, done, at(45), at(45), at(45))])
        media(Book, "book", "b1", "Book One", [(300, done, at(12), at(12), at(12))])
        # Game is excluded from the dashboard, Comic is disabled for the viewer.
        media(Game, "game", "x1", "Game One", [(600, done, at(100), at(100), at(100))])
        media(Comic, "comic", "c1", "Comic One", [(5, done, at(100), at(100), at(100))])

    def setUp(self):
        """Stub the provider lookups the annotations make."""
        patcher = patch(
            "app.providers.tvdb.get_released_episode_count",
            return_value=12,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_windows_match(self, user, excluded_media_types):
        """Compare many windows of the new path with slices of the old one."""
        old = BasicMedia.objects.recently_watched_entries(
            user,
            excluded_media_types=excluded_media_types,
        )
        self.assertGreater(len(old), 20)
        for offset in (0, 1, 3, 7, 14, 20, len(old) - 2, len(old), len(old) + 5):
            for limit in (1, 5, 14):
                with self.subTest(offset=offset, limit=limit):
                    new = BasicMedia.objects.get_recently_watched(
                        user,
                        items_limit=limit,
                        offset=offset,
                        excluded_media_types=excluded_media_types,
                    )
                    self.assertEqual(new["total"], len(old))
                    self.assertEqual(
                        [signature(entry) for entry in new["items"]],
                        [signature(entry) for entry in old[offset : offset + limit]],
                    )

    def test_seeded_library_exercises_edge_cases(self):
        """The fixture really contains the cases the window must preserve."""
        old = BasicMedia.objects.recently_watched_entries(
            self.user,
            excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
        )
        titles = {entry.item.title for entry in old}
        self.assertNotIn("Movie Beta", titles)  # newest row has progress 0
        self.assertNotIn("Never", titles)
        self.assertNotIn("Game One", titles)
        self.assertNotIn("Comic One", titles)
        self.assertNotIn("Other Movie Alpha", titles)
        seasons = {
            (entry.item.title, entry.item.season_number)
            for entry in old
            if entry.item.season_number is not None
        }
        self.assertNotIn(("show b", 1), seasons)  # progress 0
        self.assertIn(("Show A", 0), seasons)
        self.assertEqual(
            sum(1 for entry in old if getattr(entry, "is_rewatching", False)),
            2,
        )
        self.assertTrue(any(entry.next_event for entry in old))

    def test_dashboard_windows_match_full_list(self):
        """Home's exclusions (no games) page the same list as the full path."""
        self.assert_windows_match(self.user, DASHBOARD_EXCLUDED_MEDIA_TYPES)

    def test_unfiltered_windows_match_full_list(self):
        """Without exclusions games show up, still matching the full path."""
        self.assert_windows_match(self.user, None)

    def test_hidden_specials_windows_match_full_list(self):
        """hide_specials drops season 0 on both paths alike."""
        self.user.hide_specials = True
        self.user.save(update_fields=["hide_specials"])
        self.assert_windows_match(self.user, DASHBOARD_EXCLUDED_MEDIA_TYPES)

    def test_disabled_tv_windows_match_full_list(self):
        """Disabling TV drops its seasons on both paths alike."""
        self.user.tv_enabled = False
        self.user.save(update_fields=["tv_enabled"])
        self.assert_windows_match(self.user, DASHBOARD_EXCLUDED_MEDIA_TYPES)

    def test_home_window_does_not_load_whole_history(self):
        """A one-card window builds a bounded number of episode instances."""
        built = []

        def count(sender, **_kwargs):
            built.append(sender)

        post_init.connect(count, sender=Episode)
        self.addCleanup(post_init.disconnect, count, sender=Episode)
        show = TV.objects.get(user=self.user, item__media_id="100")
        for number in range(10, 40):
            season = self._season(show, number, Status.COMPLETED.value)
            self._episodes(Episode, season, [(e, at(1)) for e in range(1, 6)])
        built.clear()

        BasicMedia.objects.get_recently_watched(
            self.user,
            items_limit=1,
            excluded_media_types=DASHBOARD_EXCLUDED_MEDIA_TYPES,
        )

        # The newest play is a specials episode; its season has 2 rows.
        self.assertLessEqual(len(built), 10)
