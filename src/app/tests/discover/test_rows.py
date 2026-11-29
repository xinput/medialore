"""Tests for the Discover row registry and card hydration."""

import datetime as dt
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app import tasks
from app.discover import personal, rows
from app.discover.personal import Seed
from app.discover.rows import RowNotFound, RowSpec
from app.models import (
    TV,
    AnimeSeries,
    Item,
    MediaTypes,
    Movie,
    NetflixTop10Entry,
    Sources,
    Status,
)
from app.providers import anime_mappings, tmdb
from app.providers.services import ProviderAPIError
from users.models import User

WEEK = dt.date(2026, 11, 22)

PROVIDERS = [
    {"provider_id": pid, "provider_name": name, "image": "", "display_priority": i}
    for i, (pid, name) in enumerate(
        [(8, "Netflix"), (9, "Prime Video"), (350, "Apple TV+")],
    )
]


def _details(media_type, media_id, date="2021-05-04", providers=None):
    date_field = "release_date" if media_type == "movie" else "first_air_date"
    return {
        "media_id": media_id,
        "media_type": media_type,
        "title": f"{media_type}-{media_id}",
        "image": f"https://example.com/{media_id}.jpg",
        "details": {date_field: date},
        "providers": providers or {},
    }


def _region(*provider_ids):
    return {
        "US": {
            "flatrate": [
                {"provider_id": pid, "logo_path": f"/{pid}.png", "display_priority": i}
                for i, pid in enumerate(provider_ids)
            ],
        },
    }


def _popular(*ids):
    return [
        {
            "media_id": media_id,
            "source": "tmdb",
            "media_type": media_type,
            "title": f"{media_type}-{media_id}",
            "image": "https://example.com/p.jpg",
            "popularity": 10.0,
        }
        for media_type, media_id in ids
    ]


class RowsTestBase(TestCase):
    """Common user setup with no network access."""

    def setUp(self):
        """Clear cache and create a user with a region and services."""
        cache.clear()
        self.user = User.objects.create_user(username="u", password="p")  # noqa: S106
        self.user.watch_provider_region = "US"
        self.user.streaming_services = [350, 8]
        self.user.anime_enabled = False
        self.user.save()

    def track_movie(self, media_id, status=Status.COMPLETED):
        """Track a TMDB movie for the user."""
        item = Item.objects.create(
            media_id=str(media_id),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"M{media_id}",
        )
        Movie.objects.bulk_create([Movie(item=item, user=self.user, status=status)])


class RowSpecsTests(RowsTestBase):
    """Tests for row_specs()."""

    def test_specs_order(self):
        """Netflix TV, Netflix Films, popular in services order, picked, byw."""
        seeds = [Seed("movie", "1", "Alpha"), Seed("tv", "2", "Beta")]
        with (
            patch.object(tmdb, "region_providers", return_value=PROVIDERS),
            patch.object(personal, "seeds", return_value=seeds),
        ):
            layout = rows.row_specs(self.user)
        self.assertEqual(
            layout.rows,
            [
                RowSpec("netflix-tv", "Netflix top 10 · TV"),
                RowSpec("netflix-film", "Netflix top 10 · Films"),
                RowSpec("popular-350", "Popular on Apple TV+"),
                RowSpec("popular-8", "Popular on Netflix"),
                RowSpec("picked", "Picked for you"),
                RowSpec("byw-movie-1", "Because you watched Alpha"),
                RowSpec("byw-tv-2", "Because you watched Beta"),
            ],
        )
        self.assertFalse(layout.needs_region)
        self.assertFalse(layout.needs_services)

    def test_specs_region_unset_hides_region_rows(self):
        """UNSET region drops Netflix and popular rows but keeps personal ones."""
        self.user.watch_provider_region = "UNSET"
        seeds = [Seed("movie", "1", "Alpha")]
        with (
            patch.object(tmdb, "region_providers") as providers,
            patch.object(personal, "seeds", return_value=seeds),
        ):
            layout = rows.row_specs(self.user)
        providers.assert_not_called()
        self.assertEqual([spec.key for spec in layout.rows], ["picked", "byw-movie-1"])
        self.assertTrue(layout.needs_region)
        self.assertFalse(layout.needs_services)

    def test_specs_no_services_flag(self):
        """No services (or only stale ids) sets needs_services, no popular rows."""
        self.user.streaming_services = [12345]
        with (
            patch.object(tmdb, "region_providers", return_value=PROVIDERS),
            patch.object(personal, "seeds", return_value=[]),
        ):
            layout = rows.row_specs(self.user)
        self.assertTrue(layout.needs_services)
        self.assertEqual(
            [spec.key for spec in layout.rows],
            ["netflix-tv", "netflix-film", "picked"],
        )

    def test_specs_provider_error_drops_popular_rows(self):
        """A region provider failure gives no popular rows instead of raising."""
        error = ProviderAPIError(Sources.TMDB.value, Exception("500"))
        with (
            patch.object(tmdb, "region_providers", side_effect=error),
            patch.object(personal, "seeds", return_value=[]),
        ):
            layout = rows.row_specs(self.user)
        self.assertEqual(
            [spec.key for spec in layout.rows],
            ["netflix-tv", "netflix-film", "picked"],
        )


class NetflixRowTests(RowsTestBase):
    """Tests for the Netflix rows."""

    def _entry(self, rank, title, tmdb_id=None, week=WEEK, category="tv", **kw):
        return NetflixTop10Entry.objects.create(
            week=week,
            country=kw.pop("country", "US"),
            category=category,
            rank=rank,
            show_title=title,
            tmdb_id=tmdb_id,
            media_type=("tv" if category == "tv" else "movie") if tmdb_id else None,
        )

    def test_netflix_row_ranked_and_title_only_card(self):
        """Latest week only, by rank; unmatched titles become title-only cards."""
        self._entry(2, "Unmatched Show")
        self._entry(1, "Matched Show", tmdb_id="100")
        self._entry(1, "Old Week", tmdb_id="555", week=WEEK - dt.timedelta(days=7))
        self._entry(1, "Other Country", tmdb_id="556", country="GB")
        self._entry(1, "A Film", tmdb_id="700", category="film")
        details = _details("tv", 100, date="2024-01-02", providers=_region(8))
        with patch.object(tmdb, "tv", return_value=details) as tv:
            cards = rows.build_row(self.user, "netflix-tv")
        tv.assert_called_once_with("100")
        self.assertEqual([c.rank for c in cards], [1, 2])
        matched, unmatched = cards
        self.assertEqual(matched.title, "Matched Show")
        self.assertEqual(matched.media_id, "100")
        self.assertEqual(matched.year, 2024)
        self.assertEqual(matched.image, "https://example.com/100.jpg")
        self.assertEqual([p["provider_id"] for p in matched.providers], [8])
        self.assertEqual(matched.track_key, ("tmdb", "tv", "100"))
        self.assertIsNone(unmatched.media_id)
        self.assertEqual(unmatched.title, "Unmatched Show")
        self.assertEqual(unmatched.media_type, "tv")
        self.assertIsNone(unmatched.year)
        self.assertEqual(unmatched.providers, [])
        self.assertIsNone(unmatched.tracked_status)

    def test_netflix_row_badges_tracked(self):
        """Tracked Netflix titles keep their place and carry their status."""
        self.track_movie(700, status=Status.IN_PROGRESS)
        self._entry(1, "A Film", tmdb_id="700", category="film")
        with patch.object(tmdb, "movie", return_value=_details("movie", 700)):
            cards = rows.build_row(self.user, "netflix-film")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].tracked_status, Status.IN_PROGRESS)

    def test_netflix_mapped_title_tracked_under_tmdb_key(self):
        """A Netflix title mapped to anime but tracked via TMDB is badged."""
        self.user.anime_enabled = True
        self.track_movie(700, status=Status.PLANNING)
        self._entry(1, "A Film", tmdb_id="700", category="film")
        mapping = {"tmdb_movie:700": {"mal_anime:55:e1": {}}}
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value=mapping),
            patch.object(anime_mappings, "_get_mal_mapping", return_value=(55, None)),
            patch.object(tmdb, "movie", return_value=_details("movie", 700)),
        ):
            (card,) = rows.build_row(self.user, "netflix-film")
        self.assertTrue(card.is_anime)
        self.assertEqual(card.tracked_status, Status.PLANNING)

    def test_netflix_row_empty_enqueues_once_per_hour(self):
        """No stored rows: empty row and one refresh enqueued per hour."""
        with patch.object(tasks.refresh_netflix_top10, "delay") as delay:
            self.assertEqual(rows.build_row(self.user, "netflix-tv"), [])
            self.assertEqual(rows.build_row(self.user, "netflix-film"), [])
        delay.assert_called_once_with()


class PopularRowTests(RowsTestBase):
    """Tests for the popular rows."""

    def test_popular_badges_tracked(self):
        """Tracked titles stay in the row with their status."""
        self.track_movie(2, status=Status.COMPLETED)
        items = _popular(("tv", 1), ("movie", 2))
        with (
            patch.object(tmdb, "discover_popular", return_value=items) as popular,
            patch.object(tmdb, "tv") as tv,
            patch.object(tmdb, "movie") as movie,
        ):
            cards = rows.build_row(self.user, "popular-8")
        popular.assert_called_once_with(8, "US")
        tv.assert_not_called()
        movie.assert_not_called()
        self.assertEqual([c.media_id for c in cards], ["1", "2"])
        self.assertEqual([c.tracked_status for c in cards], [None, Status.COMPLETED])
        self.assertEqual([c.year for c in cards], [None, None])
        self.assertEqual([c.providers for c in cards], [[], []])
        self.assertEqual([c.rank for c in cards], [None, None])

    def test_popular_anime_mapped_badge(self):
        """An anime-mapped title is flagged and badged via its anime key."""
        self.user.anime_enabled = True
        item = Item.objects.create(
            media_id="901",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="A",
        )
        AnimeSeries.objects.bulk_create(
            [AnimeSeries(item=item, user=self.user, status=Status.PLANNING)]
        )
        mapping = {"tmdb_show:1:s1": {"tvdb_show:901:s1": {}}}
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value=mapping),
            patch.object(tmdb, "discover_popular", return_value=_popular(("tv", 1))),
        ):
            (card,) = rows.build_row(self.user, "popular-8")
        self.assertTrue(card.is_anime)
        self.assertEqual(card.track_key, ("tvdb", "animeseries", "901"))
        self.assertEqual(card.tracked_status, Status.PLANNING)

    def test_popular_mapped_title_tracked_under_tmdb_key(self):
        """A mapped anime tracked under its TMDB key still shows its status."""
        self.user.anime_enabled = True
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="T1",
        )
        TV.objects.bulk_create(
            [TV(item=item, user=self.user, status=Status.IN_PROGRESS)]
        )
        mapping = {"tmdb_show:1:s1": {"tvdb_show:901:s1": {}}}
        with (
            patch.object(anime_mappings, "fetch_mapping_data", return_value=mapping),
            patch.object(tmdb, "discover_popular", return_value=_popular(("tv", 1))),
        ):
            (card,) = rows.build_row(self.user, "popular-8")
        self.assertEqual(card.track_key, ("tvdb", "animeseries", "901"))
        self.assertEqual(card.tracked_status, Status.IN_PROGRESS)

    def test_popular_provider_error_propagates(self):
        """A whole-row provider failure raises so the view can offer a retry."""
        error = ProviderAPIError(Sources.TMDB.value, Exception("500"))
        with (
            patch.object(tmdb, "discover_popular", side_effect=error),
            self.assertRaises(ProviderAPIError),
        ):
            rows.build_row(self.user, "popular-8")


class CardExtraTests(RowsTestBase):
    """Tests for card_extra(), the per-card year and providers lookup."""

    def test_card_extra_orders_user_services_first(self):
        """User services come first in their saved order, the rest after."""
        details = _details("tv", 1, date="2019-03-01", providers=_region(2, 8, 9, 350))
        with patch.object(tmdb, "tv", return_value=details) as tv:
            card = rows.card_extra(self.user, "tv", "1")
        tv.assert_called_once_with("1")
        self.assertEqual(card.year, 2019)
        self.assertEqual([p["provider_id"] for p in card.providers], [350, 8, 2, 9])

    def test_card_extra_movie_uses_movie_details(self):
        """Movies read their year from release_date."""
        with patch.object(tmdb, "movie", return_value=_details("movie", 7)) as movie:
            card = rows.card_extra(self.user, "movie", "7")
        movie.assert_called_once_with("7")
        self.assertEqual(card.year, 2021)

    def test_card_extra_provider_error_leaves_card_empty(self):
        """A failing details call gives a card with no year and no providers."""
        error = ProviderAPIError(Sources.TMDB.value, Exception("500"))
        with patch.object(tmdb, "tv", side_effect=error):
            card = rows.card_extra(self.user, "tv", "1")
        self.assertIsNone(card.year)
        self.assertEqual(card.providers, [])

    def test_card_extra_without_region_raises(self):
        """UNSET or disabled region: no lookup at all."""
        for region in ("UNSET", ""):
            self.user.watch_provider_region = region
            with (
                self.subTest(region=region),
                patch.object(tmdb, "tv") as tv,
                self.assertRaises(RowNotFound),
            ):
                rows.card_extra(self.user, "tv", "1")
            tv.assert_not_called()

    def test_netflix_hydration_error_isolated_to_card(self):
        """A failing details call on a Netflix row empties only that card."""
        error = ProviderAPIError(Sources.TMDB.value, Exception("500"))

        def tv(media_id):
            if media_id == "1":
                raise error
            return _details("tv", media_id, providers=_region(8))

        for rank, tmdb_id in ((1, "1"), (2, "2")):
            NetflixTop10Entry.objects.create(
                week=WEEK,
                country="US",
                category="tv",
                rank=rank,
                show_title=f"Show {tmdb_id}",
                tmdb_id=tmdb_id,
                media_type="tv",
            )
        with patch.object(tmdb, "tv", side_effect=tv):
            cards = rows.build_row(self.user, "netflix-tv")
        self.assertEqual([c.media_id for c in cards], ["1", "2"])
        self.assertEqual(cards[0].providers, [])
        self.assertIsNone(cards[0].year)
        self.assertEqual([p["provider_id"] for p in cards[1].providers], [8])

    def test_personal_rows_make_no_details_calls(self):
        """Picked and byw rows render from their list payloads only."""
        seed = Seed("tv", "2", "Alpha")
        recs = [{**_popular(("tv", 5))[0], "reason": ["Alpha"]}]
        with (
            patch.object(personal, "seeds", return_value=[seed]),
            patch.object(personal, "picked_for_you", return_value=recs),
            patch.object(personal, "because_you_watched", return_value=recs),
            patch.object(tmdb, "tv") as tv,
            patch.object(tmdb, "movie") as movie,
        ):
            for key in ("picked", "byw-tv-2"):
                (card,) = rows.build_row(self.user, key)
                self.assertEqual(card.reason, ["Alpha"])
                self.assertEqual(card.providers, [])
                self.assertIsNone(card.year)
        tv.assert_not_called()
        movie.assert_not_called()


class PersonalRowTests(RowsTestBase):
    """Tests for the personal rows."""

    def test_byw_row_uses_matching_seed(self):
        """A byw key builds the row for the matching seed."""
        seed = Seed("movie", "1", "Alpha")
        recs = [{**_popular(("tv", 5))[0], "reason": ["Alpha"]}]
        with (
            patch.object(personal, "seeds", return_value=[seed]),
            patch.object(personal, "because_you_watched", return_value=recs) as byw,
        ):
            (card,) = rows.build_row(self.user, "byw-movie-1")
        byw.assert_called_once_with(self.user, seed)
        self.assertEqual(card.reason, ["Alpha"])
        self.assertEqual(card.media_id, "5")
        self.assertIsNone(card.tracked_status)


class RowKeyTests(RowsTestBase):
    """Tests for key validation."""

    def test_stale_byw_key_gives_empty_row(self):
        """A well-formed byw key whose seed is gone gives an empty row."""
        with (
            patch.object(personal, "seeds", return_value=[Seed("movie", "1", "A")]),
            patch.object(personal, "because_you_watched") as byw,
        ):
            self.assertEqual(rows.build_row(self.user, "byw-movie-2"), [])
        byw.assert_not_called()

    def test_unknown_key_raises(self):
        """Unknown, malformed or not-applicable keys raise RowNotFound."""
        with (
            patch.object(personal, "seeds", return_value=[Seed("movie", "1", "A")]),
            patch.object(tmdb, "discover_popular") as popular,
        ):
            for key in (
                "nope",
                "popular-abc",
                "popular-",
                "popular-999",
                "byw-book-1",
                "netflix-anime",
                "byw-movie",
            ):
                with self.subTest(key=key), self.assertRaises(RowNotFound):
                    rows.build_row(self.user, key)
            self.user.watch_provider_region = "UNSET"
            for key in ("netflix-tv", "popular-8"):
                with self.subTest(key=key), self.assertRaises(RowNotFound):
                    rows.build_row(self.user, key)
        popular.assert_not_called()
