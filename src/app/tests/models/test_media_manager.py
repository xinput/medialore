from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db.models import Prefetch
from django.test import TestCase
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    AnimeEpisode,
    AnimeSeason,
    AnimeSeries,
    Book,
    Episode,
    Game,
    Item,
    Manga,
    MediaManager,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from events.models import Event
from users.models import HomeSortChoices, MediaStatusChoices

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class MediaManagerTests(TestCase):
    """Test case for the MediaManager class."""

    def setUp(self):
        """Set up test data for MediaManager tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.metadata_patcher = patch("app.providers.services.get_media_metadata")
        self.mock_get_media_metadata = self.metadata_patcher.start()
        self.addCleanup(self.metadata_patcher.stop)

        def mock_get_media_metadata(
            media_type,
            _media_id,
            _source,
            season_numbers=None,
            _episode_number=None,
        ):
            if media_type == MediaTypes.TV.value:
                return {
                    "title": "Friends",
                    "image": "http://example.com/image.jpg",
                    "max_progress": 10,
                    "details": {"seasons": 1},
                    "related": {
                        "seasons": [
                            {
                                "season_number": 1,
                                "image": "http://example.com/image.jpg",
                            },
                        ],
                    },
                }

            if media_type == "tv_with_seasons":
                season_numbers = season_numbers or [1]
                return {
                    f"season/{season_number}": {
                        "episodes": [
                            {
                                "episode_number": i,
                                "air_date": f"2023-06-{i:02d}",
                                "image": "http://example.com/image.jpg",
                            }
                            for i in range(1, 11)
                        ],
                        "image": "http://example.com/image.jpg",
                    }
                    for season_number in season_numbers
                }

            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Friends",
                    "image": "http://example.com/image.jpg",
                    "max_progress": 10,
                    "episodes": [
                        {
                            "episode_number": i,
                            "air_date": f"2023-06-{i:02d}",
                            "image": "http://example.com/image.jpg",
                        }
                        for i in range(1, 11)
                    ],
                }

            max_progress_by_type = {
                MediaTypes.MOVIE.value: 1,
                MediaTypes.ANIME.value: 24,
                MediaTypes.MANGA.value: 300,
                MediaTypes.GAME.value: 240,
                MediaTypes.BOOK.value: 500,
                MediaTypes.BOARDGAME.value: 1,
            }
            return {"max_progress": max_progress_by_type.get(media_type)}

        self.mock_get_media_metadata.side_effect = mock_get_media_metadata

        # Enable all media types that have a user-facing "show in lists" preference
        # field today. AnimeSeries/AnimeSeason/AnimeEpisode have models (Tasks 3-5)
        # but no *_enabled preference field yet — that's UI work for a later phase.
        no_enabled_field_media_types = {
            MediaTypes.ANIME_SERIES.value,
            MediaTypes.ANIME_SEASON.value,
            MediaTypes.ANIME_EPISODE.value,
        }
        for media_type in MediaTypes.values:
            if media_type in no_enabled_field_media_types:
                continue
            setattr(self.user, f"{media_type.lower()}_enabled", True)
        self.user.save()

        self.movie_item = Item.objects.create(
            media_id="550",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Fight Club",
            image="http://example.com/fightclub.jpg",
        )

        self.anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cowboy Bebop",
            image="http://example.com/bebop.jpg",
        )

        self.game_item = Item.objects.create(
            media_id="1234",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="The Last of Us",
            image="http://example.com/tlou.jpg",
        )

        self.book_item = Item.objects.create(
            media_id="OL21733390M",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="1984",
            image="http://example.com/1984.jpg",
        )

        self.manga_item = Item.objects.create(
            media_id="2",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Berserk",
            image="http://example.com/berserk.jpg",
        )

        self.movie = Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=9,
        )

        self.anime = Anime.objects.create(
            item=self.anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=10,
            progress=13,
        )

        self.game = Game.objects.create(
            item=self.game_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=7,
            progress=120,
        )

        self.book = Book.objects.create(
            item=self.book_item,
            user=self.user,
            status=Status.PLANNING.value,
            score=0,
        )

        self.manga = Manga.objects.create(
            item=self.manga_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=10,
            progress=100,
        )

        self.season1_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        self.season1 = Season.objects.create(
            item=self.season1_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=8,
        )

        self.tv = TV.objects.get(user=self.user)

        for i in range(1, 5):
            episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Friends S1E{i}",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=i,
            )

            watched_episodes = 3
            if i <= watched_episodes:
                Episode.objects.create(
                    item=episode_item,
                    related_season=self.season1,
                    end_date=datetime(2023, 6, i, 0, 0, tzinfo=UTC),
                )

        for i in range(4, 7):
            Event.objects.create(
                item=self.anime_item,
                content_number=i + 13,
                datetime=timezone.now() + timedelta(days=i),
                notification_sent=False,
            )

    def test_get_historical_models(self):
        """Test the get_historical_models method."""
        manager = MediaManager()
        historical_models = manager.get_historical_models()

        # Every MediaTypes value has a registered model (and historical shadow
        # model) as of Task 5 — AnimeSeries/AnimeSeason/AnimeEpisode included.
        expected_models = [
            f"historical{media_type}" for media_type in MediaTypes.values
        ]
        self.assertEqual(historical_models, expected_models)

    def test_get_media_list_with_status_filter(self):
        """Test the get_media_list method with status filter."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=Status.IN_PROGRESS.value,
            sort_filter="score",
        )

        self.assertEqual(len(media_list), 1)
        self.assertEqual(media_list[0], self.anime)

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        self.assertEqual(len(media_list), 1)

    def test_get_media_list_with_search(self):
        """Test the get_media_list method with search parameter."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
            search="Cowboy",
        )

        self.assertEqual(len(media_list), 1)

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
            search="Naruto",
        )

        self.assertEqual(len(media_list), 0)

    def test_get_media_list_picks_the_repeat_with_the_latest_end_date(self):
        """Test the shown repeat is picked by end_date, not created_at.

        When an item has multiple rows (repeat watches), the one shown
        must be whichever has the most recent end_date - not whichever
        happens to have the highest created_at.

        These normally agree for live usage (each repeat is created one at
        a time, as the user actually rewatches). They can diverge for
        bulk-imported data: a CSV/API import can insert a batch of repeat
        rows for the same item in one go, in an order unrelated to their
        real end_date chronology - reproducing a real user-reported bug
        where an old row (created last in the import batch) shadowed a
        genuinely more recent rewatch.
        """
        manager = MediaManager()
        item = Item.objects.create(
            media_id="repeat-item",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Repeatedly Watched Movie",
            image="http://example.com/image.jpg",
        )

        # Created first (earlier created_at), but the MORE RECENT watch.
        recent_watch = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=datetime(2026, 7, 2, 14, 22, tzinfo=UTC),
        )
        # Created second (same-or-later created_at - "wins" or ties under
        # the old created_at-based ordering), but the OLDER watch.
        old_watch = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=datetime(2020, 10, 17, 18, 37, tzinfo=UTC),
        )
        self.assertGreaterEqual(old_watch.created_at, recent_watch.created_at)

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter=None,
        )

        matching = [media for media in media_list if media.item_id == item.id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].pk, recent_watch.pk)
        self.assertEqual(matching[0].repeats, 2)

    def test_get_media_list_prefers_an_in_progress_repeat_over_a_completed_one(self):
        """Test an in-progress rewatch outranks an older completed one.

        It's more "current" than an older completed watch, even though it
        has no date to sort by - it must still be the row shown, not
        silently outranked by NULL sorting last.
        """
        manager = MediaManager()
        item = Item.objects.create(
            media_id="in-progress-repeat-item",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Currently Rewatching Movie",
            image="http://example.com/image.jpg",
        )

        completed_watch = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=datetime(2020, 10, 17, 18, 37, tzinfo=UTC),
        )
        in_progress_watch = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.assertIsNone(in_progress_watch.end_date)
        self.assertGreaterEqual(
            in_progress_watch.created_at,
            completed_watch.created_at,
        )

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter=None,
        )

        matching = [media for media in media_list if media.item_id == item.id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].pk, in_progress_watch.pk)

    def test_get_media_list_season_hides_specials_when_enabled(self):
        """Season 0 (specials) are excluded from the Season list when enabled."""
        specials_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=0,
        )
        Season.objects.create(
            item=specials_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )
        self.assertEqual(len(media_list), 2)

        self.user.hide_specials = True
        self.user.save()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )
        self.assertEqual(len(media_list), 1)
        self.assertEqual(media_list[0], self.season1)

    def test_get_media_list_animeseason_hides_specials_when_enabled(self):
        """Season 0 (specials) are excluded from the AnimeSeason list when enabled."""
        series_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Tokyo Ghoul",
        )
        series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)

        specials_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=0,
            title="Tokyo Ghoul",
        )
        specials_season = AnimeSeason(
            item=specials_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(specials_season)

        season1_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
            title="Tokyo Ghoul",
        )
        season1 = AnimeSeason(
            item=season1_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(season1)

        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME_SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )
        self.assertEqual(len(media_list), 2)

        self.user.hide_specials = True
        self.user.save()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME_SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )
        self.assertEqual(len(media_list), 1)
        self.assertEqual(media_list[0], season1)

    def test_apply_prefetch_related(self):
        """Test the _apply_prefetch_related method."""
        manager = MediaManager()

        queryset = TV.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.TV.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 2)

        queryset = Season.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.SEASON.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 2)

        queryset = Movie.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.MOVIE.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 1)

        queryset = AnimeSeries.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.ANIME_SERIES.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 2)

        queryset = AnimeSeason.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.ANIME_SEASON.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 2)

    def _create_anime_series_with_season_and_episode(self):
        """Create an AnimeSeries -> AnimeSeason -> AnimeEpisode chain via save_base().

        Uses save_base() throughout (mirroring the phase 3b migration command's
        technique) so creation never triggers the real save() cascade's live
        metadata fetch - this test only needs the prefetch shape, not the
        cascade's side effects.
        """
        series_item = Item.objects.create(
            media_id="500",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Prefetch Test Anime",
        )
        series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)

        season_item = Item.objects.create(
            media_id="500",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
            title="Prefetch Test Anime",
        )
        season = AnimeSeason(
            item=season_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(season)

        episode_item = Item.objects.create(
            media_id="500",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Prefetch Test Anime",
        )
        episode = AnimeEpisode(related_season=season, item=episode_item)
        AnimeEpisode.save_base(episode)

        return series

    def test_get_media_list_with_prefetch_related_animeseries(self):
        """Test get_media_list prefetches anime_seasons/episodes for AnimeSeries."""
        self._create_anime_series_with_season_and_episode()
        manager = MediaManager()

        animeseries_list = list(
            manager.get_media_list(
                user=self.user,
                media_type=MediaTypes.ANIME_SERIES.value,
                status_filter=MediaStatusChoices.ALL,
                sort_filter=None,
            ),
        )

        for series in animeseries_list:
            seasons = list(series.anime_seasons.all())
            for season in seasons:
                list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for series in animeseries_list:
                seasons = list(series.anime_seasons.all())
                for season in seasons:
                    list(season.episodes.all())

    def test_get_media_list_with_prefetch_related_animeseason(self):
        """Test get_media_list prefetches episodes for AnimeSeason."""
        self._create_anime_series_with_season_and_episode()
        manager = MediaManager()

        animeseason_list = list(
            manager.get_media_list(
                user=self.user,
                media_type=MediaTypes.ANIME_SEASON.value,
                status_filter=MediaStatusChoices.ALL,
                sort_filter=None,
            ),
        )

        for season in animeseason_list:
            list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for season in animeseason_list:
                list(season.episodes.all())

    def test_get_media_list_with_prefetch_related(self):
        """Test the get_media_list method with prefetch_related for TV and Season."""
        manager = MediaManager()

        tv_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.TV.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        tv_list = list(tv_list)

        for tv in tv_list:
            seasons = list(tv.seasons.all())
            for season in seasons:
                list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for tv in tv_list:
                seasons = list(tv.seasons.all())
                for season in seasons:
                    list(season.episodes.all())

        season_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        season_list = list(season_list)

        for season in season_list:
            list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for season in season_list:
                list(season.episodes.all())

    def test_sort_media_list(self):
        """Test the _sort_media_list method."""
        manager = MediaManager()

        season2_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends Season 2",
            image="http://example.com/image.jpg",
            season_number=2,
        )

        season2 = Season.objects.create(
            item=season2_item,
            related_tv=self.tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=7,
        )

        for i in range(1, 3):
            episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Friends S2E{i}",
                image="http://example.com/image.jpg",
                season_number=2,
                episode_number=i,
            )

            Episode.objects.create(
                item=episode_item,
                related_season=season2,
                end_date=datetime(2023, 7, i, 0, 0, tzinfo=UTC),
            )

        season3_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends Season 3",
            image="http://example.com/image.jpg",
            season_number=3,
        )

        Season.objects.create(
            item=season3_item,
            related_tv=self.tv,
            user=self.user,
            status=Status.PLANNING.value,
            score=0,
        )

        queryset = Season.objects.filter(user=self.user).select_related("item")
        queryset = manager._apply_prefetch_related(queryset, MediaTypes.SEASON.value)

        sorted_queryset = manager._sort_media_list(
            queryset,
            "start_date",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].item.title, "Friends")
        self.assertEqual(seasons[1].item.title, "Friends Season 2")
        self.assertEqual(seasons[2].item.title, "Friends Season 3")

        sorted_queryset = manager._sort_media_list(
            queryset,
            "end_date",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].item.title, "Friends Season 2")
        self.assertEqual(seasons[1].item.title, "Friends")
        self.assertEqual(seasons[2].item.title, "Friends Season 3")

        sorted_queryset = manager._sort_media_list(
            queryset,
            "score",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].score, 8)  # Season 1
        self.assertEqual(seasons[1].score, 7)  # Season 2
        self.assertEqual(seasons[2].score, 0)  # Season 3

        tv_queryset = TV.objects.filter(user=self.user).select_related("item")
        tv_queryset = manager._apply_prefetch_related(tv_queryset, MediaTypes.TV.value)

        sorted_tv = manager._sort_media_list(
            tv_queryset,
            "progress",
            MediaTypes.TV.value,
        )
        tv_shows = list(sorted_tv)

        self.assertEqual(tv_shows[0].item.title, "Friends")

        sorted_tv = manager._sort_media_list(
            tv_queryset,
            "start_date",
            MediaTypes.TV.value,
        )
        tv_shows = list(sorted_tv)

        self.assertEqual(tv_shows[0].item.title, "Friends")

        movie_queryset = Movie.objects.filter(user=self.user).select_related("item")
        sorted_movies = manager._sort_media_list(
            movie_queryset,
            "title",
            MediaTypes.MOVIE.value,
        )
        movies = list(sorted_movies)

        self.assertEqual(movies[0].item.title, "Fight Club")

    def test_sort_media_list_animeseries_and_animeseason(self):
        """Test _sort_media_list mirrors TV/Season sorting for ANIME_SERIES/ANIME_SEASON."""  # noqa: E501, W505
        manager = MediaManager()

        def _create_anime(media_id, title, end_dates):
            series_item = Item.objects.create(
                media_id=media_id,
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SERIES.value,
                title=title,
            )
            series = AnimeSeries(
                item=series_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            AnimeSeries.save_base(series)

            season_item = Item.objects.create(
                media_id=media_id,
                source=Sources.TVDB.value,
                media_type=MediaTypes.ANIME_SEASON.value,
                season_number=1,
                title=title,
            )
            season = AnimeSeason(
                item=season_item,
                related_series=series,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            AnimeSeason.save_base(season)

            for i, end_date in enumerate(end_dates, start=1):
                episode_item = Item.objects.create(
                    media_id=media_id,
                    source=Sources.TVDB.value,
                    media_type=MediaTypes.ANIME_EPISODE.value,
                    season_number=1,
                    episode_number=i,
                    title=f"{title} E{i}",
                )
                episode = AnimeEpisode(
                    related_season=season,
                    item=episode_item,
                    end_date=end_date,
                )
                AnimeEpisode.save_base(episode)

            return series, season

        _create_anime(
            "600",
            "Anime A",
            [datetime(2023, 7, 1, tzinfo=UTC), datetime(2023, 7, 2, tzinfo=UTC)],
        )
        _create_anime("700", "Anime B", [datetime(2023, 8, 1, tzinfo=UTC)])

        series_queryset = AnimeSeries.objects.filter(user=self.user).select_related(
            "item",
        )

        sorted_series = list(
            manager._sort_media_list(
                series_queryset,
                "end_date",
                MediaTypes.ANIME_SERIES.value,
            ),
        )
        self.assertEqual(
            [s.item.title for s in sorted_series],
            ["Anime B", "Anime A"],
        )

        sorted_series = list(
            manager._sort_media_list(
                series_queryset,
                "start_date",
                MediaTypes.ANIME_SERIES.value,
            ),
        )
        self.assertEqual(
            [s.item.title for s in sorted_series],
            ["Anime A", "Anime B"],
        )

        sorted_series = list(
            manager._sort_media_list(
                series_queryset,
                "progress",
                MediaTypes.ANIME_SERIES.value,
            ),
        )
        self.assertEqual(sorted_series[0].item.title, "Anime A")

        season_queryset = AnimeSeason.objects.filter(user=self.user).select_related(
            "item",
        )

        sorted_seasons = list(
            manager._sort_media_list(
                season_queryset,
                "end_date",
                MediaTypes.ANIME_SEASON.value,
            ),
        )
        self.assertEqual(
            [s.item.title for s in sorted_seasons],
            ["Anime B", "Anime A"],
        )

        sorted_seasons = list(
            manager._sort_media_list(
                season_queryset,
                "progress",
                MediaTypes.ANIME_SEASON.value,
            ),
        )
        self.assertEqual(sorted_seasons[0].item.title, "Anime A")

    def test_get_media_list_sort_by_item_field(self):
        """Test the get_media_list method with sorting by item field."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="title",
        )

        self.assertEqual(media_list[0], self.movie)

    def test_get_media_list_sort_by_regular_field(self):
        """Test the get_media_list method with sorting by regular field."""
        manager = MediaManager()

        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        anime2 = Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        self.assertEqual(media_list.first(), self.anime)
        self.assertEqual(media_list.last(), anime2)

    def test_get_media_types_to_process(self):
        """Test the _get_media_types_to_process method."""
        manager = MediaManager()

        media_types = manager._get_media_types_to_process(
            self.user,
            MediaTypes.ANIME.value,
        )
        self.assertEqual(media_types, [MediaTypes.ANIME.value])

        media_types = manager._get_media_types_to_process(self.user, None)

        self.assertNotIn(MediaTypes.TV.value, media_types)
        self.assertNotIn(MediaTypes.ANIME_SERIES.value, media_types)
        self.assertIn(MediaTypes.ANIME_SEASON.value, media_types)
        self.assertIn(MediaTypes.ANIME.value, media_types)
        self.assertIn(MediaTypes.MOVIE.value, media_types)
        self.assertIn(MediaTypes.GAME.value, media_types)
        self.assertIn(MediaTypes.BOOK.value, media_types)
        self.assertIn(MediaTypes.MANGA.value, media_types)

        # Disable some media types
        self.user.anime_enabled = False
        self.user.manga_enabled = False
        self.user.save()

        media_types = manager._get_media_types_to_process(self.user, None)
        self.assertNotIn(MediaTypes.ANIME.value, media_types)
        self.assertNotIn(MediaTypes.MANGA.value, media_types)
        self.assertIn(MediaTypes.MOVIE.value, media_types)

    def test_get_home_status_flat_combines_types_and_annotates_home_fields(self):
        """Test get_home_status_flat combines every type and annotates fields."""
        manager = MediaManager()

        movie_item = Item.objects.create(
            media_id="551",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Before Sunrise",
            image="http://example.com/before-sunrise.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        Event.objects.create(
            item=self.anime_item,
            content_number=14,
            datetime=timezone.now() - timedelta(days=1),
            notification_sent=True,
        )

        home_status = manager.get_home_status_flat(
            user=self.user,
            status=Status.IN_PROGRESS.value,
            sort_by=HomeSortChoices.UPCOMING,
            items_limit=14,
        )

        media_types = {media.item.media_type for media in home_status["items"]}
        self.assertNotIn(MediaTypes.TV.value, media_types)
        self.assertCountEqual(
            media_types,
            [
                MediaTypes.SEASON.value,
                MediaTypes.MOVIE.value,
                MediaTypes.ANIME.value,
                MediaTypes.MANGA.value,
                MediaTypes.GAME.value,
            ],
        )

        anime = next(
            media
            for media in home_status["items"]
            if media.item.media_type == MediaTypes.ANIME.value
        )
        self.assertEqual(anime.max_progress, 14)
        self.assertIsNotNone(anime.next_event)
        self.assertEqual(anime.next_event.content_number, 17)

        movie = next(
            media
            for media in home_status["items"]
            if media.item.media_type == MediaTypes.MOVIE.value
        )
        self.assertEqual(movie.max_progress, 1)
        self.assertIsNone(movie.next_event)

    def test_get_home_status_flat_load_more_returns_remaining_items(self):
        """Test get_home_status_flat returns the remaining items for load-more."""
        manager = MediaManager()

        for media_id, title in (
            ("OL1M", "Dune"),
            ("OL2M", "Foundation"),
            ("OL3M", "Hyperion"),
        ):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.OPENLIBRARY.value,
                media_type=MediaTypes.BOOK.value,
                title=title,
                image="http://example.com/book.jpg",
            )
            Book.objects.create(
                item=item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        # self.book ("1984") is the only other Planning item in setUp, so
        # this is a clean 4-book flat list to page through.
        initial_page = manager.get_home_status_flat(
            user=self.user,
            status=Status.PLANNING.value,
            sort_by=HomeSortChoices.TITLE,
            items_limit=2,
        )
        load_more_page = manager.get_home_status_flat(
            user=self.user,
            status=Status.PLANNING.value,
            sort_by=HomeSortChoices.TITLE,
            items_limit=2,
            load_more=True,
        )

        self.assertEqual(initial_page["total"], 4)
        self.assertEqual(
            [media.item.title for media in initial_page["items"]],
            ["1984", "Dune"],
        )
        self.assertEqual(load_more_page["total"], 4)
        self.assertEqual(
            [media.item.title for media in load_more_page["items"]],
            ["Foundation", "Hyperion"],
        )

    def test_annotate_next_event(self):
        """Test the _annotate_next_event method."""
        manager = MediaManager()

        queryset = Anime.objects.filter(user=self.user.id).select_related("item")
        anime_list = list(queryset)

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        # Annotate next_event
        manager._annotate_next_event(anime_list)

        self.assertIsNotNone(anime_list[0].next_event)
        self.assertEqual(anime_list[0].next_event.item, self.anime_item)

        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )

        Event.objects.create(
            item=anime_item2,
            content_number=1,
            datetime=timezone.now() - timedelta(days=1),
            notification_sent=True,
        )

        queryset = Anime.objects.filter(
            user=self.user.id,
            item=anime_item2,
        ).select_related("item")
        anime_list = list(queryset)

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        # Annotate next_event
        manager._annotate_next_event(anime_list)

        self.assertIsNone(anime_list[0].next_event)

    def test_sort_home_media(self):
        """Test the _sort_home_media method."""
        manager = MediaManager()

        anime_list = []

        # Anime with next event and high completion
        anime1 = self.anime
        anime1.max_progress = 20
        anime1.progress = 13
        anime1.next_event = Event.objects.filter(item=self.anime_item).first()
        anime_list.append(anime1)

        # Anime with no next event and low completion
        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        anime2 = Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
            progress=5,
        )
        anime2.max_progress = 100
        anime2.next_event = None
        anime_list.append(anime2)

        # Anime with next event and medium completion
        anime_item3 = Item.objects.create(
            media_id="6",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Attack on Titan",
            image="http://example.com/aot.jpg",
        )

        anime3 = Anime.objects.create(
            item=anime_item3,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=9,
            # Below the mocked ANIME max_progress (24, see setUp) so this
            # doesn't coincidentally auto-complete inside process_progress()
            # (self.progress == max_progress -> status flips to Completed,
            # end_date gets set) - progress/max_progress are overridden
            # in-memory below anyway, purely for the sort-function assertions.
            progress=1,
        )
        anime3.progress = 30
        anime3.max_progress = 50
        anime3.next_event = Event.objects.create(
            item=anime_item3,
            content_number=31,
            datetime=timezone.now() + timedelta(days=10),  # Further in the future
            notification_sent=False,
        )
        anime_list.append(anime3)

        sorted_list = manager._sort_home_media(
            anime_list,
            HomeSortChoices.UPCOMING,
        )
        # Items with next_event should come first, sorted by datetime
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_home_media(anime_list, HomeSortChoices.TITLE)
        self.assertEqual(
            sorted_list,
            sorted(anime_list, key=lambda x: x.item.title.lower()),
        )

        sorted_list = manager._sort_home_media(
            anime_list,
            HomeSortChoices.COMPLETION,
        )
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_home_media(
            anime_list,
            HomeSortChoices.EPISODES_LEFT,
        )
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_home_media(
            anime_list, sort_by=HomeSortChoices.RECENT
        )
        self.assertEqual(sorted_list, [anime3, anime2, anime1])

    def test_annotate_max_progress(self):
        """Test the annotate_max_progress method."""
        manager = MediaManager()

        movie_list = list(Movie.objects.filter(user=self.user.id))
        manager.annotate_max_progress(movie_list, MediaTypes.MOVIE.value)
        self.assertEqual(movie_list[0].max_progress, 1)

        anime_list = list(
            Anime.objects.filter(user=self.user.id).select_related("item"),
        )

        Event.objects.create(
            item=self.anime_item,
            content_number=20,
            datetime=timezone.now() - timedelta(days=20),
            notification_sent=True,
        )

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        manager.annotate_max_progress(anime_list, MediaTypes.ANIME.value)
        self.assertEqual(anime_list[0].max_progress, 20)

        tv_list = TV.objects.filter(user=self.user.id)

        Event.objects.create(
            item=self.season1_item,
            content_number=10,
            datetime=timezone.now() - timedelta(days=10),
        )

        # Prefetch events
        tv_list = tv_list.prefetch_related(
            Prefetch(
                "seasons__item__event_set",
                queryset=Event.objects.all(),
                to_attr="prefetched_events",
            ),
        )

        manager._annotate_tv_released_episodes(tv_list, timezone.now())
        self.assertEqual(tv_list[0].max_progress, 10)

    @patch("app.providers.tvdb.get_series_episodes")
    def test_annotate_max_progress_animeseason_counts_only_released_episodes(
        self,
        mock_get_series_episodes,
    ):
        """Test AnimeSeason max_progress counts released episodes, not all of them."""
        series_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Tokyo Ghoul",
        )
        series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)

        season_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
            title="Tokyo Ghoul",
        )
        season = AnimeSeason(
            item=season_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(season)

        now = timezone.now()
        mock_get_series_episodes.return_value = [
            {
                "seasonNumber": 1,
                "number": 1,
                "aired": (now - timedelta(days=10)).date().isoformat(),
            },
            {
                "seasonNumber": 1,
                "number": 2,
                "aired": (now - timedelta(days=3)).date().isoformat(),
            },
            {
                "seasonNumber": 1,
                "number": 3,
                "aired": (now + timedelta(days=4)).date().isoformat(),
            },
        ]

        manager = MediaManager()
        season_list = [season]
        manager.annotate_max_progress(season_list, MediaTypes.ANIME_SEASON.value)

        self.assertEqual(season_list[0].max_progress, 2)
        mock_get_series_episodes.assert_called_once_with("600")

    def test_get_media(self):
        """Test the get_media method."""
        manager = MediaManager()

        tv = manager.get_media(
            user=self.user,
            media_type=MediaTypes.TV.value,
            instance_id=self.tv.id,
        )

        self.assertEqual(tv, self.tv)

        season = manager.get_media(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            instance_id=self.season1.id,
        )

        self.assertEqual(season, self.season1)

        episode = manager.get_media(
            user=self.user,
            media_type=MediaTypes.EPISODE.value,
            instance_id=self.season1.episodes.first().id,
        )

        self.assertIsNotNone(episode)
        self.assertEqual(episode.item.episode_number, 1)

        with self.assertRaises(Movie.DoesNotExist):
            manager.get_media(
                user=self.user,
                media_type=MediaTypes.MOVIE.value,
                instance_id=9999,  # Non-existent ID
            )

    def test_filter_media(self):
        """Test the filter_media method."""
        manager = MediaManager()

        tv = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
        ).first()

        self.assertEqual(tv, self.tv)

        season = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            season_number=1,
        ).first()

        self.assertEqual(season, self.season1)

        episode = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.EPISODE.value,
            source=Sources.TMDB.value,
            season_number=1,
            episode_number=1,
        ).first()

        self.assertIsNotNone(episode)
        self.assertEqual(episode.item.episode_number, 1)

        non_existent = manager.filter_media(
            user=self.user,
            media_id="9999",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        ).first()

        self.assertIsNone(non_existent)

    def test_filter_media_scopes_animeseason_by_season_number(self):
        """Test filter_media filters AnimeSeason by season_number, not just series."""
        series_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Tokyo Ghoul",
        )
        series = AnimeSeries(
            item=series_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeries.save_base(series)

        season1_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=1,
            title="Tokyo Ghoul",
        )
        season1 = AnimeSeason(
            item=season1_item,
            related_series=series,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        AnimeSeason.save_base(season1)

        season2_item = Item.objects.create(
            media_id="600",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            season_number=2,
            title="Tokyo Ghoul",
        )
        season2 = AnimeSeason(
            item=season2_item,
            related_series=series,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        AnimeSeason.save_base(season2)

        manager = MediaManager()

        result = manager.filter_media(
            user=self.user,
            media_id="600",
            media_type=MediaTypes.ANIME_SEASON.value,
            source=Sources.TVDB.value,
            season_number=2,
        ).first()

        self.assertEqual(result, season2)

    def test_get_media_prefetch_keeps_max_progress(self):
        """The returned instance carries the max_progress annotation."""
        media = MediaManager().get_media_prefetch(
            self.user,
            MediaTypes.MOVIE.value,
            self.movie.id,
        )

        self.assertEqual(media.max_progress, 1)
