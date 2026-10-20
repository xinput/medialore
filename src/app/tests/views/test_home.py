import datetime
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    Anime,
    AnimeSeason,
    AnimeSeries,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from events.models import Event
from users.models import HomeSortChoices


class HomeViewTests(TestCase):
    """Test the home view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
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
                    "title": "Test TV Show",
                    "image": "http://example.com/image.jpg",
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
                season_number = season_numbers[0]
                return {
                    "title": "Test TV Show",
                    "image": "http://example.com/image.jpg",
                    "details": {"seasons": 1},
                    f"season/{season_number}": {
                        "episodes": [{"id": i} for i in range(1, 11)],
                    },
                    "related": {
                        "seasons": [
                            {
                                "season_number": season_number,
                                "image": "http://example.com/image.jpg",
                            },
                        ],
                    },
                }

            if media_type == MediaTypes.SEASON.value:
                return {
                    "title": "Test TV Show",
                    "image": "http://example.com/image.jpg",
                    "max_progress": 10,
                    "season/1": {
                        "episodes": [{"id": i} for i in range(1, 11)],
                    },
                }

            if media_type == MediaTypes.ANIME.value:
                return {
                    "title": "Test Anime",
                    "image": "http://example.com/image.jpg",
                    "max_progress": 24,
                }

            if media_type == MediaTypes.MOVIE.value:
                return {
                    "title": "Planned Movie",
                    "image": "http://example.com/image.jpg",
                    "max_progress": 1,
                }

            return {"max_progress": None}

        self.mock_get_media_metadata.side_effect = mock_get_media_metadata

        season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        base_watched_at = timezone.now()
        for i in range(1, 6):  # Create 5 episodes
            episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="Test TV Show",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=i,
            )
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=base_watched_at - timezone.timedelta(days=6 - i),
            )

        anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
        )
        Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=10,
        )

        movie_item = Item.objects.create(
            media_id="10",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Planned Movie",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.PLANNING.value,
        )

    def test_home_view(self):
        """Test the home view displays in-progress and planning media."""
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/home.html")

        self.assertIn("home_sections", response.context)

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        self.assertIn(Status.IN_PROGRESS.value, sections_by_key)
        self.assertIn(Status.PLANNING.value, sections_by_key)

        in_progress_section = sections_by_key[Status.IN_PROGRESS.value]
        planning_section = sections_by_key[Status.PLANNING.value]

        in_progress_types = {
            media.item.media_type
            for media in in_progress_section["media_list"]["items"]
        }
        # In Progress only ever shows Season/AnimeSeason - Anime (a movie)
        # is IN_PROGRESS in setUp too but must not appear here.
        self.assertIn(MediaTypes.SEASON.value, in_progress_types)
        self.assertNotIn(MediaTypes.ANIME.value, in_progress_types)

        planning_types = {
            media.item.media_type for media in planning_section["media_list"]["items"]
        }
        self.assertIn(MediaTypes.MOVIE.value, planning_types)

        self.assertIn("sort_choices", response.context)
        self.assertEqual(response.context["sort_choices"], HomeSortChoices.choices)
        self.assertEqual(in_progress_section["count"], 1)
        self.assertEqual(planning_section["count"], 1)

        season = in_progress_section["media_list"]["items"][0]
        self.assertEqual(season.progress, 5)

        planning_movie = planning_section["media_list"]["items"][0]
        self.assertEqual(planning_movie.status, Status.PLANNING.value)

    def test_home_view_shows_rewatching_badge_on_in_progress_card(self):
        """The In Progress card flags rewatches instead of implying "barely started".

        The setUp season has already watched episodes 1-5 in order
        (progress=5). Rewatching episode 1 now makes progress drop back to
        1, even though episode 5 already has watch history - without a
        "Rewatching" indicator this reads as "barely started" instead of
        "partway through a second pass".
        """
        episode_1_item = Item.objects.get(
            media_id="1668",
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_1_item,
            related_season=Season.objects.get(user=self.user),
            end_date=timezone.now(),
        )

        response = self.client.get(reverse("home"))

        season = next(
            media
            for media in response.context["home_sections"][0]["media_list"]["items"]
            if media.item.media_type == MediaTypes.SEASON.value
        )
        self.assertTrue(season.is_rewatching)
        self.assertContains(response, "Rewatching")

    def test_home_view_with_sort(self):
        """Test the home view with sorting parameter."""
        response = self.client.get(reverse("home") + "?sort=completion")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["current_sort"], "completion")

        self.user.refresh_from_db()
        self.assertEqual(self.user.home_sort, "completion")

    @patch("app.providers.services.get_media_metadata")
    def test_home_view_htmx_load_more(self, mock_get_media_metadata):
        """Test the HTMX load more functionality."""
        mock_get_media_metadata.return_value = {
            "title": "Test TV Show",
            "image": "http://example.com/image.jpg",
            "season/1": {
                "episodes": [{"id": 1}, {"id": 2}, {"id": 3}],  # 3 episodes
            },
            "related": {
                "seasons": [
                    {"season_number": 1, "image": "http://example.com/image.jpg"},
                ],  # Only one season
            },
        }

        for i in range(6, 20):  # Create 14 more TV shows (we already have 1)
            season_item = Item.objects.create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title=f"Test TV Show {i}",
                image="http://example.com/image.jpg",
                season_number=1,
            )
            season = Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

            episode_item = Item.objects.create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Test TV Show {i}",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=1,
            )
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=timezone.now(),
            )

        # Now test the load more functionality
        response = self.client.get(
            reverse("home"),
            headers={"hx-request": "true"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/home_grid.html")

        self.assertIn("media_list", response.context)
        self.assertEqual(response.context["home_status"], Status.IN_PROGRESS.value)

        self.assertIn("items", response.context["media_list"])
        self.assertIn("total", response.context["media_list"])

        # Since we're loading more (items after the first 14),
        # we should have at least 1 item in the response
        self.assertEqual(len(response.context["media_list"]["items"]), 1)
        self.assertEqual(
            response.context["media_list"]["total"],
            15,
        )  # 15 TV shows total

    def test_home_view_includes_planning_animeseason(self):
        """Test the planning section includes an AnimeSeason on the watchlist."""
        series_item = Item.objects.create(
            media_id="267440",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SERIES.value,
            title="Attack on Titan",
            image="http://example.com/image.jpg",
        )
        series = AnimeSeries.objects.create(
            item=series_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        season_item = Item.objects.create(
            media_id="267440",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="Attack on Titan",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        AnimeSeason.objects.create(
            item=season_item,
            user=self.user,
            related_series=series,
            status=Status.PLANNING.value,
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        planning_section = sections_by_key[Status.PLANNING.value]

        animeseasons = [
            media
            for media in planning_section["media_list"]["items"]
            if media.item.media_type == MediaTypes.ANIME_SEASON.value
        ]
        self.assertEqual(len(animeseasons), 1)
        self.assertEqual(animeseasons[0].status, Status.PLANNING.value)

    def test_home_view_htmx_load_more_for_planning(self):
        """Test the HTMX load more functionality for planning media."""
        for i in range(1, 16):
            movie_item = Item.objects.create(
                media_id=f"planning-{i}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Planned Movie {i}",
                image="http://example.com/image.jpg",
            )
            Movie.objects.create(
                item=movie_item,
                user=self.user,
                status=Status.PLANNING.value,
            )

        response = self.client.get(
            reverse("home") + f"?load_status={Status.PLANNING.value}",
            headers={"hx-request": "true"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/home_grid.html")
        self.assertEqual(response.context["home_status"], Status.PLANNING.value)
        self.assertIn("media_list", response.context)
        self.assertEqual(len(response.context["media_list"]["items"]), 2)
        self.assertEqual(response.context["media_list"]["total"], 16)

    def test_home_view_recently_watched_section(self):
        """Test Recently Watched sorts by recency, ignoring the sort param.

        Includes any-status items, sorted by recency regardless of the
        sort query param.
        """
        old_movie_item = Item.objects.create(
            media_id="900",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="A Old Movie",
            image="http://example.com/image.jpg",
        )
        old_movie = Movie.objects.create(
            item=old_movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        Movie.objects.filter(pk=old_movie.pk).update(
            progressed_at=timezone.now() - timezone.timedelta(days=30),
        )

        new_movie_item = Item.objects.create(
            media_id="901",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Z New Movie",
            image="http://example.com/image.jpg",
        )
        new_movie = Movie.objects.create(
            item=new_movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        Movie.objects.filter(pk=new_movie.pk).update(
            progressed_at=timezone.now(),
        )

        # sort=title would put "A Old Movie" before "Z New Movie" - Recently
        # Watched must ignore that and stay sorted by recency.
        response = self.client.get(reverse("home") + "?sort=title")

        self.assertEqual(response.context["current_sort"], "title")

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        self.assertIn("recently_watched", sections_by_key)
        recently_watched = sections_by_key["recently_watched"]
        self.assertEqual(recently_watched["display"]["label"], "Timeline")

        movies = recently_watched["media_list"]["items"]
        titles_in_order = [movie.item.title for movie in movies]

        self.assertLess(
            titles_in_order.index("Z New Movie"),
            titles_in_order.index("A Old Movie"),
        )

    def test_home_view_planning_excludes_games(self):
        """Games get their own section, not a slice of the dashboard."""
        game_item = Item.objects.create(
            media_id="2000",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Planned Game",
            image="http://example.com/game.jpg",
        )
        Game.objects.create(
            item=game_item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        planning_section = sections_by_key[Status.PLANNING.value]
        planning_types = {
            media.item.media_type for media in planning_section["media_list"]["items"]
        }

        self.assertNotIn(MediaTypes.GAME.value, planning_types)
        # The setUp Movie should still show up - only Game is excluded.
        self.assertIn(MediaTypes.MOVIE.value, planning_types)

    def test_home_view_recently_watched_excludes_games(self):
        """Games get their own section, not a slice of the dashboard."""
        game_item = Item.objects.create(
            media_id="2001",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Completed Game",
            image="http://example.com/game.jpg",
        )
        Game.objects.create(
            item=game_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=120,
        )

        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        recently_watched_types = {
            media.item.media_type
            for media in sections_by_key["recently_watched"]["media_list"]["items"]
        }

        self.assertNotIn(MediaTypes.GAME.value, recently_watched_types)

    def test_home_view_recently_watched_sorts_by_end_date_not_progressed_at(self):
        """Test end_date, not progressed_at, is the primary recency signal.

        A row with an older end_date but a newer progressed_at (e.g. edited
        after the fact) must still sort as the older watch.
        """
        older_item = Item.objects.create(
            media_id="902",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Older By End Date",
            image="http://example.com/image.jpg",
        )
        older = Movie.objects.create(
            item=older_item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=timezone.now() - timezone.timedelta(days=10),
        )
        Movie.objects.filter(pk=older.pk).update(progressed_at=timezone.now())

        newer_item = Item.objects.create(
            media_id="903",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Newer By End Date",
            image="http://example.com/image.jpg",
        )
        newer = Movie.objects.create(
            item=newer_item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=timezone.now(),
        )
        Movie.objects.filter(pk=newer.pk).update(
            progressed_at=timezone.now() - timezone.timedelta(days=10),
        )

        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        titles_in_order = [
            media.item.title
            for media in sections_by_key["recently_watched"]["media_list"]["items"]
        ]

        self.assertLess(
            titles_in_order.index("Newer By End Date"),
            titles_in_order.index("Older By End Date"),
        )

    def test_home_view_renders_all_three_section_labels(self):
        """Test all three section headers render, including the new one."""
        response = self.client.get(reverse("home"))

        self.assertContains(response, "Continue")
        self.assertContains(response, "Planning")
        self.assertContains(response, "Timeline")

    def test_home_view_last_watched_caption_only_on_recently_watched_cards(self):
        """Test the last-watched caption appears exactly once per item.

        Appears once per Recently Watched item that has watch data, and
        nowhere else on the page.
        """
        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        recently_watched_items_count = sum(
            1
            for media in sections_by_key["recently_watched"]["media_list"]["items"]
            if media.progressed_at
        )

        self.assertContains(
            response,
            "data-last-watched",
            count=recently_watched_items_count,
        )

    def test_home_view_no_last_watched_caption_when_progressed_at_is_none(self):
        """Test the caption doesn't render as 'Last watched: None'.

        Hidden entirely for a Recently Watched item with no watch data.
        """
        season_item = Item.objects.create(
            media_id="9999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Unwatched Season",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        self.assertIsNone(season.progressed_at)

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Last watched: None")

    @staticmethod
    def _mock_single_episode_season(media_type, *_args, **_kwargs):
        """Metadata fixture for a season whose only known episode is #3.

        Watching it completes the season, keeping it out of the In
        Progress section so a Recently Watched card can be checked in
        isolation.
        """
        if media_type in ("tv_with_seasons", MediaTypes.TV.value):
            return {
                "title": "Watched Season",
                "image": "http://example.com/image.jpg",
                "details": {"seasons": 1},
                "season/1": {"episodes": [{"episode_number": 3}]},
                "related": {"seasons": [{"season_number": 1}]},
            }
        return {"max_progress": None}

    def _create_completed_season_with_last_episode_3(self, media_id):
        self.mock_get_media_metadata.side_effect = self._mock_single_episode_season

        season_item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Watched Season",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Watched Season",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=3,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )
        season.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        return season

    def test_home_view_recently_watched_shows_last_watched_episode_number(self):
        """Test the caption includes the episode, not just the date.

        Applies to a Recently Watched season card.
        """
        self._create_completed_season_with_last_episode_3(media_id="9998")

        response = self.client.get(reverse("home"))

        self.assertContains(response, "E3")

    def test_home_view_recently_watched_cards_have_no_progress_buttons(self):
        """Test Recently Watched cards are informational only.

        No +/- progress-edit controls, unlike the same card in other
        sections.
        """
        season = self._create_completed_season_with_last_episode_3(media_id="9997")

        response = self.client.get(reverse("home"))

        progress_edit_url = reverse("progress_edit", args=["season", season.id])
        self.assertNotContains(response, progress_edit_url)

    def test_home_view_recently_watched_shows_rewatched_episode_not_finale(self):
        """Test the caption follows a rewatch, not the season's finale.

        Rewatching an earlier episode of an already-completed season
        updates the 'Last watched' caption to that episode, instead of
        always showing the finale (media.progress caps at the highest
        known episode number once a season is Completed, which isn't the
        same thing as which episode was watched most recently).
        """

        def mock_three_episode_season(media_type, *_args, **_kwargs):
            if media_type in ("tv_with_seasons", MediaTypes.TV.value):
                return {
                    "title": "Watched Season",
                    "image": "http://example.com/image.jpg",
                    "details": {"seasons": 1},
                    "season/1": {
                        "episodes": [
                            {"episode_number": 1},
                            {"episode_number": 2},
                            {"episode_number": 3},
                        ],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            return {"max_progress": None}

        self.mock_get_media_metadata.side_effect = mock_three_episode_season

        season_item = Item.objects.create(
            media_id="9996",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Watched Season",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        base_time = timezone.now() - timezone.timedelta(days=2)
        episode_1_item = None
        for episode_number in (1, 2, 3):
            episode_item = Item.objects.create(
                media_id="9996",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="Watched Season",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=episode_number,
            )
            if episode_number == 1:
                episode_1_item = episode_item
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=base_time + timezone.timedelta(minutes=episode_number),
            )

        season.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)

        # Rewatch episode 1 (same Item, a new watch record) - it's now the
        # most recently watched episode, even though episode 3 is still the
        # highest known episode number.
        Episode.objects.create(
            item=episode_1_item,
            related_season=season,
            end_date=timezone.now(),
        )

        response = self.client.get(reverse("home"))

        self.assertContains(response, "E1")

    def test_home_view_recently_watched_excludes_never_watched_items(self):
        """Test a never-watched Season never appears in Recently Watched.

        A Season with zero watched episodes (progressed_at is None, e.g. a
        newly added, unwatched TV season) never appears in the Recently
        Watched section, even though HomeSortChoices.RECENT falls back to
        created_at for items with no progressed_at.
        """
        season_item = Item.objects.create(
            media_id="9999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Unwatched Season",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        titles = [
            media.item.title
            for media in sections_by_key["recently_watched"]["media_list"]["items"]
        ]

        self.assertNotIn("Unwatched Season", titles)

    def test_home_view_recently_watched_excludes_never_watched_flat_media(self):
        """Test a never-watched flat-media item is excluded too.

        A Movie (or any media type with no episode-level progressed_at
        override) that's only ever been added to a watchlist - progress=0,
        never actually watched - must not appear in Recently Watched.

        Unlike Season/TV/AnimeSeries/AnimeSeason, Movie's progressed_at is
        the raw MonitorField, which is never None (it defaults to "now" at
        creation time) - so "progressed_at is not None" can't be used to
        detect "never watched" for this media type. A newly-imported batch
        of watchlist movies would otherwise all cluster at the top of
        Recently Watched, sorted by their shared import timestamp, despite
        none of them ever having been watched.
        """
        movie_item = Item.objects.create(
            media_id="9998",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Unwatched Watchlist Movie",
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=0,
        )

        response = self.client.get(reverse("home"))

        sections_by_key = {
            section["key"]: section for section in response.context["home_sections"]
        }
        titles = [
            media.item.title
            for media in sections_by_key["recently_watched"]["media_list"]["items"]
        ]

        self.assertNotIn("Unwatched Watchlist Movie", titles)

    def test_home_view_recently_watched_load_all_links_to_dedicated_page(self):
        """Test the dashboard's Recently Watched "Load all" is a page link.

        Episode-level expansion can make this list huge, so it must send
        the user to its own page instead of dumping everything into the
        dashboard via HTMX.
        """
        for i in range(1, 16):
            movie_item = Item.objects.create(
                media_id=f"link-{i}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Link Movie {i}",
                image="http://example.com/image.jpg",
            )
            Movie.objects.create(
                item=movie_item,
                user=self.user,
                status=Status.COMPLETED.value,
            )

        response = self.client.get(reverse("home"))

        self.assertContains(response, f'href="{reverse("timeline")}"')
        self.assertNotContains(response, "load_status=recently_watched")

    def test_home_rails_and_no_remote_placeholder(self):
        """Test Recently watched and Planning render as rails without IMG_NONE.

        Images used to start with IMG_NONE (a TMDB-hosted file the browser
        often cannot load) until lazysizes swapped in the real poster, so
        every page change flashed broken-image icons.
        """
        response = self.client.get(reverse("home"))
        content = response.content.decode()

        self.assertIn("snap-x", content)
        self.assertNotIn(f'src="{settings.IMG_NONE}"', content)
        self.assertIn('loading="lazy"', content)


class TimelinePageViewTests(TestCase):
    """Test the Timeline page (everything watched, grouped by month)."""

    def setUp(self):
        """Create a user, log in, and mock provider metadata for Movie."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        metadata_patcher = patch("app.providers.services.get_media_metadata")
        mock_get_media_metadata = metadata_patcher.start()
        mock_get_media_metadata.return_value = {
            "title": "Mock Movie",
            "image": "http://example.com/image.jpg",
            "max_progress": 1,
        }
        self.addCleanup(metadata_patcher.stop)

    def _movie(self, media_id, title, end_date):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
            image="http://example.com/image.jpg",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=end_date,
        )

    def _two_months(self):
        self._movie(
            "1",
            "October Movie",
            datetime.datetime(2026, 10, 16, 20, tzinfo=datetime.UTC),
        )
        self._movie(
            "2",
            "September Movie",
            datetime.datetime(2026, 9, 27, 20, tzinfo=datetime.UTC),
        )

    def test_timeline_shows_newest_month_first(self):
        """Only the newest month renders; a button loads the next older one."""
        self._two_months()

        response = self.client.get(reverse("timeline"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/timeline.html")
        self.assertContains(response, '<h1 class="page-title">Timeline</h1>', html=True)
        self.assertContains(response, "October 2026")
        self.assertContains(response, "October Movie")
        self.assertNotContains(response, "September Movie")
        self.assertContains(response, "Load September 2026")
        self.assertContains(response, f"{reverse('timeline')}?month=2026-09")

    def test_timeline_htmx_loads_the_requested_month(self):
        """The Load button's request returns that month and no further button."""
        self._two_months()

        response = self.client.get(
            reverse("timeline") + "?month=2026-09",
            headers={"hx-request": "true"},
        )

        self.assertTemplateUsed(response, "app/components/timeline_month.html")
        self.assertContains(response, "September Movie")
        self.assertNotContains(response, "October Movie")
        self.assertIsNone(response.context["next_month"])

    def test_timeline_month_without_entries_falls_back_to_older_month(self):
        """A month with nothing watched shows the next older month instead."""
        self._two_months()

        response = self.client.get(reverse("timeline") + "?month=2026-09-xx")
        self.assertEqual(response.context["month"].key, "2026-10")

        response = self.client.get(reverse("timeline") + "?month=2026-10")
        self.assertEqual(response.context["month"].key, "2026-10")

        self._movie(
            "3", "July Movie", datetime.datetime(2026, 7, 2, tzinfo=datetime.UTC)
        )
        response = self.client.get(reverse("timeline") + "?month=2026-08")
        self.assertEqual(response.context["month"].key, "2026-07")

    def test_timeline_runs_toggle_is_off_by_default(self):
        """Without ?runs=1 the checkbox is unchecked and Load keeps it off."""
        self._two_months()

        response = self.client.get(reverse("timeline"))
        self.assertFalse(response.context["runs"])
        self.assertNotContains(response, "runs=1")

        response = self.client.get(reverse("timeline") + "?runs=1")
        self.assertTrue(response.context["runs"])
        self.assertContains(response, "?month=2026-09&amp;runs=1")

    def test_timeline_runs_render_one_card_per_run(self):
        """?runs=1 shows back-to-back episodes as one card with a count."""

        def metadata(media_type, *_args, **_kwargs):
            if media_type in ("tv_with_seasons", MediaTypes.TV.value):
                return {
                    "title": "Run Show",
                    "image": "http://example.com/image.jpg",
                    "details": {"seasons": 1},
                    "season/1": {
                        "episodes": [{"episode_number": n} for n in (1, 2, 3)],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            return {"max_progress": None}

        with patch("app.providers.services.get_media_metadata", side_effect=metadata):
            season_item = Item.objects.create(
                media_id="run",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Run Show",
                image="http://example.com/image.jpg",
                season_number=1,
            )
            season = Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            for number, day in ((1, 10), (2, 11)):
                episode_item = Item.objects.create(
                    media_id="run",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    title="Run Show",
                    image="http://example.com/image.jpg",
                    season_number=1,
                    episode_number=number,
                )
                Episode.objects.create(
                    item=episode_item,
                    related_season=season,
                    end_date=datetime.datetime(2026, 10, day, 20, tzinfo=datetime.UTC),
                )

            flat = self.client.get(reverse("timeline"))
            grouped = self.client.get(reverse("timeline") + "?runs=1")

        self.assertEqual(len(flat.context["month"].items), 2)
        self.assertEqual(len(grouped.context["month"].items), 1)
        self.assertEqual(grouped.context["month"].watched_count, 2)
        self.assertContains(grouped, "2 ep")
        self.assertContains(grouped, "S1E1\N{EN DASH}E2")
        self.assertContains(grouped, 'title="10 Oct\N{EN DASH}11 Oct"')

    def test_timeline_marks_rewatches_and_hides_next_release(self):
        """A rewatch of a Completed season shows the badge; no release badge.

        The season-level Rewatching flag only covers In Progress seasons,
        so a full rewatch of a finished show never showed it. Each card is
        one play, so plays of an episode watched before count as rewatches.
        The Timeline is a log of past watches, so it leaves out the next
        release that Planning cards show.
        """

        def metadata(media_type, *_args, **_kwargs):
            if media_type in ("tv_with_seasons", MediaTypes.TV.value):
                return {
                    "title": "Finished Show",
                    "image": "http://example.com/image.jpg",
                    "details": {"seasons": 1},
                    "season/1": {
                        "episodes": [{"episode_number": n} for n in (1, 2)],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            return {"max_progress": None}

        with patch("app.providers.services.get_media_metadata", side_effect=metadata):
            season_item = Item.objects.create(
                media_id="done",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Finished Show",
                image="http://example.com/image.jpg",
                season_number=1,
            )
            season = Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.PLANNING.value,
            )
            for number in (1, 2):
                episode_item = Item.objects.create(
                    media_id="done",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    title="Finished Show",
                    image="http://example.com/image.jpg",
                    season_number=1,
                    episode_number=number,
                )
                for day in (number, 10 + number):
                    Episode.objects.create(
                        item=episode_item,
                        related_season=season,
                        end_date=datetime.datetime(
                            2026, 9, day, 20, tzinfo=datetime.UTC
                        ),
                    )
            Event.objects.create(
                item=season_item,
                content_number=3,
                datetime=timezone.now() + timezone.timedelta(days=3),
                notification_sent=False,
            )

            season.refresh_from_db()
            self.assertEqual(season.status, Status.COMPLETED.value)
            response = self.client.get(reverse("timeline"))

        entries = response.context["month"].items
        self.assertEqual(
            [
                (entry.last_watched_episode_number, entry.is_rewatching)
                for entry in entries
            ],
            [(2, True), (1, True), (2, False), (1, False)],
        )
        self.assertContains(
            response, '<span class="sr-only">Rewatching</span>', count=2
        )
        # The entries know the next release; only the template leaves it out
        self.assertIsNotNone(entries[0].next_event)
        self.assertNotContains(response, "Next release:")

    def test_timeline_empty(self):
        """No watched media shows the empty state, not a month."""
        response = self.client.get(reverse("timeline"))

        self.assertIsNone(response.context["month"])
        self.assertContains(response, "Nothing watched yet")

    def test_old_recently_watched_url_redirects(self):
        """/recently-watched bookmarks land on the Timeline page."""
        response = self.client.get("/recently-watched?month=2026-09")

        self.assertRedirects(
            response,
            reverse("timeline") + "?month=2026-09",
            fetch_redirect_response=False,
        )
