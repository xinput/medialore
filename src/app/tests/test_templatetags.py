from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import Item, MediaTypes, Sources
from app.templatetags import app_tags


class AppTagsTests(TestCase):
    """Test the app template tags."""

    def setUp(self):
        """Set up test data."""
        # Create a sample item for testing
        self.tv_item = Item(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Test TV Show",
        )

        self.season_item = Item(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            season_number=1,
        )

        self.episode_item = Item(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test TV Show",
            season_number=1,
            episode_number=1,
        )

        # Create a dict version for testing dict-based functions
        self.tv_dict = {
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.TV.value,
            "title": "Test TV Show",
        }

        self.season_dict = {
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.SEASON.value,
            "title": "Test TV Show",
            "season_number": 1,
        }

        self.episode_dict = {
            "media_id": "1668",
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.EPISODE.value,
            "title": "Test TV Show",
            "season_number": 1,
            "episode_number": 1,
        }

        self.animeseason_item = Item(
            media_id="305074",
            source=Sources.TVDB.value,
            media_type=MediaTypes.ANIME_SEASON.value,
            title="My Hero Academia",
            season_number=1,
        )

        self.animeseason_dict = {
            "media_id": "305074",
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.ANIME_SEASON.value,
            "title": "My Hero Academia",
            "season_number": 1,
        }

    @patch("pathlib.Path.stat")
    def test_get_static_file_mtime(self, mock_stat):
        """Test the get_static_file_mtime tag."""
        # Mock the stat method to return a fixed mtime
        mock_stat_result = MagicMock()
        mock_stat_result.st_mtime = 1234567890
        mock_stat.return_value = mock_stat_result

        # Test with a valid file
        result = app_tags.get_static_file_mtime("css/style.css")
        self.assertEqual(result, "?1234567890")

        # Test with file not found
        mock_stat.side_effect = OSError()
        result = app_tags.get_static_file_mtime("nonexistent.css")
        self.assertEqual(result, "")

    @override_settings(URLS=["https://almanac.example.com:8924"])
    def test_absolute_app_url(self):
        """Test the absolute_app_url tag."""
        result = app_tags.absolute_app_url({}, "/webhook/jellyfin/token")

        self.assertEqual(
            result,
            "https://almanac.example.com:8924/webhook/jellyfin/token",
        )

    def test_no_underscore(self):
        """Test the no_underscore filter."""
        self.assertEqual(app_tags.no_underscore("hello_world"), "hello world")
        self.assertEqual(
            app_tags.no_underscore("test_string_with_underscores"),
            "test string with underscores",
        )
        self.assertEqual(
            app_tags.no_underscore("no_underscores_here"),
            "no underscores here",
        )

    def test_slug(self):
        """Test the slug filter."""
        # Test normal slugification
        self.assertEqual(app_tags.slug("Hello World"), "hello-world")

        # Test with special characters
        self.assertEqual(app_tags.slug("Anime: 31687"), "anime-31687")
        self.assertEqual(app_tags.slug("★★★"), "%E2%98%85%E2%98%85%E2%98%85")
        self.assertEqual(app_tags.slug("[Oshi no Ko]"), "oshi-no-ko")
        self.assertEqual(app_tags.slug("_____"), "_____")

    def test_media_type_readable(self):
        """Test the media_type_readable filter."""
        # Test all media types from the MediaTypes class
        for media_type, label in MediaTypes.choices:
            self.assertEqual(app_tags.media_type_readable(media_type), label)

    def test_media_type_readable_plural(self):
        """Test the media_type_readable_plural filter."""
        # Test all media types from the MediaTypes class
        for media_type, label in MediaTypes.choices:
            singular = label

            # Special cases that don't change in plural form
            unchanged = singular.lower() in [
                MediaTypes.ANIME.value,
                MediaTypes.MANGA.value,
            ] or singular.endswith("Series")
            expected = singular if unchanged else f"{singular}s"

            self.assertEqual(app_tags.media_type_readable_plural(media_type), expected)

    def test_default_source(self):
        """Test the default_source filter."""
        # Test all media types from the MediaTypes class
        for media_type in MediaTypes.values:
            result = app_tags.default_source(media_type)

            # Check that it returns a non-empty string
            self.assertTrue(isinstance(result, str))
            self.assertTrue(len(result) > 0)

            # This implicitly checks that all media types are handled
        try:
            app_tags.default_source(media_type)
        except KeyError:
            self.fail(f"default_source raised KeyError for {media_type}")

    def test_media_past_verb(self):
        """Test the media_past_verb filter."""
        # Test all media types
        for media_type in MediaTypes.values:
            result = app_tags.media_past_verb(media_type)

            # Check that it returns a non-empty string
            self.assertTrue(isinstance(result, str))

    def test_sample_search(self):
        """Test the sample_search filter."""
        # Test all media types
        no_sample_query_types = (
            MediaTypes.SEASON.value,
            MediaTypes.EPISODE.value,
            MediaTypes.ANIME_SEASON.value,
            MediaTypes.ANIME_EPISODE.value,
        )
        for media_type in MediaTypes.values:
            if media_type in no_sample_query_types:
                # Skip season and episode types for sample_search
                continue

            result = app_tags.sample_search(media_type)

            self.assertIn("/search", result)
            self.assertIn(f"media_type={media_type}", result)
            self.assertIn("q=", result)

    def test_media_color(self):
        """Test the media_color filter."""
        # Test all media types
        for media_type in MediaTypes.values:
            result = app_tags.media_color(media_type)

            # Check that it returns a non-empty string
            self.assertTrue(isinstance(result, str))

    @override_settings(TRACK_TIME=True)
    def test_now_plus_minutes_with_time(self):
        """Test now plus minutes with TRACK_TIME enabled."""
        with (
            timezone.override("UTC"),
            patch("django.utils.timezone.now") as mock_now,
        ):
            mock_now.return_value = timezone.datetime(
                2025,
                3,
                29,
                12,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )

            self.assertEqual(app_tags.now_plus_minutes(90), "2025-03-29T13:30")

    @override_settings(TRACK_TIME=False)
    def test_now_plus_minutes_without_time(self):
        """Test now plus minutes with TRACK_TIME disabled."""
        with (
            timezone.override("UTC"),
            patch("django.utils.timezone.now") as mock_now,
        ):
            mock_now.return_value = timezone.datetime(
                2025,
                3,
                29,
                12,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )

            self.assertEqual(app_tags.now_plus_minutes(90), "2025-03-29")

    @override_settings(TRACK_TIME=False)
    def test_natural_day(self):
        """Test the natural_day filter."""
        # Create mock user with date_format preference
        mock_user = MagicMock()
        mock_user.date_format = "Y-m-d"
        mock_user.time_format = "H:i"

        # Mock current date to March 29, 2025
        with patch("django.utils.timezone.now") as mock_now:
            # Use timezone.datetime to create timezone-aware datetimes
            mock_now.return_value = timezone.datetime(
                2025,
                3,
                29,
                12,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )

            # Test today
            today = timezone.datetime(
                2025,
                3,
                29,
                15,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )
            self.assertEqual(app_tags.natural_day(today, mock_user), "Today 15:00")

            # Test tomorrow
            tomorrow = timezone.datetime(
                2025,
                3,
                30,
                15,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )
            self.assertEqual(
                app_tags.natural_day(tomorrow, mock_user),
                "Tomorrow 15:00",
            )

            # Test further away
            further = timezone.datetime(
                2025,
                4,
                10,
                15,
                0,
                0,
                tzinfo=timezone.get_current_timezone(),
            )
            self.assertEqual(
                app_tags.natural_day(further, mock_user),
                "2025-04-10 15:00",
            )

    def test_media_url(self):
        """Test the media_url filter."""
        # Test with object for TV
        tv_url = app_tags.media_url(self.tv_item)
        expected_tv_url = reverse(
            "media_details",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.TV.value,
                "media_id": "1668",
                "title": "test-tv-show",
            },
        )
        self.assertEqual(tv_url, expected_tv_url)

        # Test with dict for TV
        tv_dict_url = app_tags.media_url(self.tv_dict)
        self.assertEqual(tv_dict_url, expected_tv_url)

        # Test with object for Season
        season_url = app_tags.media_url(self.season_item)
        expected_season_url = reverse(
            "season_details",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.TV.value,
                "media_id": "1668",
                "title": "test-tv-show",
                "season_number": 1,
            },
        )
        self.assertEqual(season_url, expected_season_url)

        # Test with dict for Season
        season_dict_url = app_tags.media_url(self.season_dict)
        self.assertEqual(season_dict_url, expected_season_url)

        # Test with object for AnimeSeason
        animeseason_url = app_tags.media_url(self.animeseason_item)
        expected_animeseason_url = reverse(
            "season_details",
            kwargs={
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.ANIME_SERIES.value,
                "media_id": "305074",
                "title": "my-hero-academia",
                "season_number": 1,
            },
        )
        self.assertEqual(animeseason_url, expected_animeseason_url)

        # Test with dict for AnimeSeason
        animeseason_dict_url = app_tags.media_url(self.animeseason_dict)
        self.assertEqual(animeseason_dict_url, expected_animeseason_url)

    def test_component_id(self):
        """Test the component_id tag."""
        # Test with object for TV
        tv_id = app_tags.component_id("card", self.tv_item)
        self.assertEqual(tv_id, "card-tv-1668")

        # Test with dict for TV
        tv_dict_id = app_tags.component_id("card", self.tv_dict)
        self.assertEqual(tv_dict_id, "card-tv-1668")

        # Test with object for Season
        season_id = app_tags.component_id("card", self.season_item)
        self.assertEqual(season_id, "card-season-1668-1")

        # Test with dict for Season
        season_dict_id = app_tags.component_id("card", self.season_dict)
        self.assertEqual(season_dict_id, "card-season-1668-1")

        # Test with object for Episode
        episode_id = app_tags.component_id("card", self.episode_item)
        self.assertEqual(episode_id, "card-episode-1668-1-1")

        # Test with dict for Episode
        episode_dict_id = app_tags.component_id("card", self.episode_dict)
        self.assertEqual(episode_dict_id, "card-episode-1668-1-1")

    def test_media_view_url(self):
        """Test the media_view_url tag."""
        # Test with object for TV
        tv_modal = app_tags.media_view_url("track_modal", self.tv_item)
        expected_tv_modal = reverse(
            "track_modal",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.TV.value,
                "media_id": "1668",
            },
        )
        self.assertEqual(tv_modal, expected_tv_modal)

        # Test with dict for TV
        tv_dict_modal = app_tags.media_view_url("track_modal", self.tv_dict)
        self.assertEqual(tv_dict_modal, expected_tv_modal)

        # Test with object for Episode
        episode_modal = app_tags.media_view_url("history_modal", self.episode_item)
        expected_episode_modal = reverse(
            "history_modal",
            kwargs={
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1668",
                "season_number": 1,
                "episode_number": 1,
            },
        )
        self.assertEqual(episode_modal, expected_episode_modal)

        # Test with dict for Episode
        episode_dict_modal = app_tags.media_view_url("history_modal", self.episode_dict)
        self.assertEqual(episode_dict_modal, expected_episode_modal)

    def test_unicode_icon(self):
        """Test the unicode_icon tag for all media types."""
        # Test all media types from MediaTypes
        for media_type in MediaTypes.values:
            try:
                result = app_tags.unicode_icon(media_type)
                # Just check that we get a non-empty string
                self.assertTrue(isinstance(result, str))
                self.assertTrue(len(result) > 0)
            except KeyError:
                self.fail(f"unicode_icon raised KeyError for {media_type}")

    def test_icon_media_types(self):
        """Test the icon tag for all media types."""
        # Test all media types from MediaTypes
        for media_type in MediaTypes.values:
            try:
                # Test with both active and inactive states
                active_result = app_tags.icon(media_type, is_active=True)
                inactive_result = app_tags.icon(media_type, is_active=False)

                # Just check that we get a non-empty string
                self.assertTrue(isinstance(active_result, str))
                self.assertTrue(len(active_result) > 0)
                self.assertTrue(isinstance(inactive_result, str))
                self.assertTrue(len(inactive_result) > 0)
            except KeyError:
                self.fail(f"icon raised KeyError for {media_type}")

    def test_show_media_score(self):
        """Test if we should show media rating or not."""
        # Create mock users
        mock_user_show = MagicMock()
        mock_user_show.hide_zero_rating = False

        mock_user_hide = MagicMock()
        mock_user_hide.hide_zero_rating = True

        # With hide_zero_rating=False, show all non-None scores
        self.assertTrue(app_tags.show_media_score(1, mock_user_show))
        self.assertTrue(app_tags.show_media_score(0, mock_user_show))
        self.assertFalse(app_tags.show_media_score(None, mock_user_show))

        # With hide_zero_rating=True, hide zero scores
        self.assertTrue(app_tags.show_media_score(1, mock_user_hide))
        self.assertFalse(app_tags.show_media_score(0, mock_user_hide))
        self.assertFalse(app_tags.show_media_score(None, mock_user_hide))

    def test_seconds_to_duration(self):
        """Test conversion of seconds to human-readable duration."""
        self.assertIsNone(app_tags.seconds_to_duration(None))
        self.assertIsNone(app_tags.seconds_to_duration(0))

        cases = [
            (5 * 60, "5m"),  # exactly 5m
            (10 * 60, "10m"),  # exactly 10m
            (12 * 60, "10m"),  # 12m -> 10m (< 13m)
            (13 * 60, "15m"),  # 13m -> 15m
            (15 * 60, "15m"),  # exactly 15m
            (20 * 60, "20m"),  # exactly 20m
            (25 * 60, "25m"),  # exactly 25m
            (27 * 60, "25m"),  # 27m -> 25m (< 28m)
            (28 * 60, "30m"),  # 28m -> 30m
            (30 * 60, "30m"),  # exactly 30m
            (40 * 60, "30m"),  # 40m -> 30m (< 45m)
            (45 * 60, "1h"),  # 45m -> 1h
            (60 * 60, "1h"),  # exactly 1h
            (65 * 60, "1h"),  # 1h 5m -> 1h
            (75 * 60, "1h 30m"),  # 1h 15m -> 1h 30m
            (90 * 60, "1h 30m"),  # exactly 1h 30m
            (105 * 60, "2h"),  # 1h 45m -> 2h
        ]
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(app_tags.seconds_to_duration(seconds), expected)


class SidebarSearchMediaTypesTests(TestCase):
    """Test get_sidebar_media_types and get_search_media_types for the anime merge."""

    def setUp(self):
        """Create a user with both anime types enabled by default."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def test_get_sidebar_media_types_dedupes_anime_and_animeseries(self):
        """Test the sidebar shows one Anime entry when both anime types are enabled."""
        self.user.anime_enabled = True
        self.user.animeseries_enabled = True
        self.user.save(update_fields=["anime_enabled", "animeseries_enabled"])

        sidebar_types = app_tags.get_sidebar_media_types(self.user)
        anime_entries = [
            item
            for item in sidebar_types
            if item["media_type"] == MediaTypes.ANIME.value
        ]
        animeseries_entries = [
            item
            for item in sidebar_types
            if item["media_type"] == MediaTypes.ANIME_SERIES.value
        ]

        self.assertEqual(len(anime_entries), 1)
        self.assertEqual(anime_entries[0]["display_name"], "Anime")
        self.assertEqual(len(animeseries_entries), 0)

    def test_get_sidebar_media_types_shows_anime_when_only_animeseries_enabled(self):
        """Test the sidebar still shows an Anime entry when only animeseries is on."""
        self.user.anime_enabled = False
        self.user.animeseries_enabled = True
        self.user.save(update_fields=["anime_enabled", "animeseries_enabled"])

        sidebar_types = app_tags.get_sidebar_media_types(self.user)
        anime_entries = [
            item
            for item in sidebar_types
            if item["media_type"] == MediaTypes.ANIME.value
        ]

        self.assertEqual(len(anime_entries), 1)
        self.assertEqual(anime_entries[0]["display_name"], "Anime")

    def test_get_search_media_types_dedupes_and_relabels_anime(self):
        """Test search collapses to one TVDB-backed 'Anime' option when both enabled."""
        self.user.anime_enabled = True
        self.user.animeseries_enabled = True
        self.user.save(update_fields=["anime_enabled", "animeseries_enabled"])

        search_types = app_tags.get_search_media_types(self.user)
        anime_entries = [
            item for item in search_types if item["value"] == MediaTypes.ANIME.value
        ]
        animeseries_entries = [
            item
            for item in search_types
            if item["value"] == MediaTypes.ANIME_SERIES.value
        ]

        self.assertEqual(len(anime_entries), 0)
        self.assertEqual(len(animeseries_entries), 1)
        self.assertEqual(animeseries_entries[0]["display"], "Anime")

    def test_get_search_media_types_falls_back_to_legacy_anime_when_alone(self):
        """Test search still offers legacy Anime when TVDB anime is disabled."""
        self.user.anime_enabled = True
        self.user.animeseries_enabled = False
        self.user.save(update_fields=["anime_enabled", "animeseries_enabled"])

        search_types = app_tags.get_search_media_types(self.user)
        anime_entries = [
            item for item in search_types if item["value"] == MediaTypes.ANIME.value
        ]

        self.assertEqual(len(anime_entries), 1)
        self.assertEqual(anime_entries[0]["display"], "Anime")

    def test_normalize_anime_search_type_maps_legacy_to_tvdb(self):
        """Test the legacy Anime type normalizes to the TVDB one when available."""
        self.user.animeseries_enabled = True
        self.user.save(update_fields=["animeseries_enabled"])

        result = app_tags.normalize_anime_search_type(MediaTypes.ANIME.value, self.user)

        self.assertEqual(result, MediaTypes.ANIME_SERIES.value)

    def test_normalize_anime_search_type_passes_through_when_tvdb_disabled(self):
        """Test the legacy Anime type is left alone when TVDB anime isn't enabled."""
        self.user.animeseries_enabled = False
        self.user.save(update_fields=["animeseries_enabled"])

        result = app_tags.normalize_anime_search_type(MediaTypes.ANIME.value, self.user)

        self.assertEqual(result, MediaTypes.ANIME.value)

    def test_normalize_anime_search_type_passes_through_other_types(self):
        """Test non-anime media types are returned unchanged."""
        result = app_tags.normalize_anime_search_type(MediaTypes.MOVIE.value, self.user)

        self.assertEqual(result, MediaTypes.MOVIE.value)


class DisplayTitleTests(TestCase):
    """Test the display_title filter's title_language preference handling."""

    def setUp(self):
        """Create a user and a TMDB-sourced movie item with both titles set."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        self.item = Item(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Ein Deutscher Titel",
            title_en="An English Title",
        )

    def test_default_preference_shows_default_title(self):
        """Test the "default" preference (unchanged behavior) shows item.title."""
        self.user.title_language = "default"

        self.assertEqual(
            app_tags.display_title(self.item, self.user),
            "Ein Deutscher Titel",
        )

    def test_en_preference_shows_title_en_when_set(self):
        """Test the "en" preference shows title_en when it's populated."""
        self.user.title_language = "en"

        self.assertEqual(
            app_tags.display_title(self.item, self.user),
            "An English Title",
        )

    def test_en_preference_falls_back_when_title_en_empty(self):
        """Test the "en" preference falls back to item.title when title_en is empty.

        Covers manual entries and TMDB content with no English translation -
        both leave title_en at its default "".
        """
        self.user.title_language = "en"
        self.item.title_en = ""

        self.assertEqual(
            app_tags.display_title(self.item, self.user),
            "Ein Deutscher Titel",
        )

    def test_season_suffix_applied_to_swapped_title(self):
        """Test a season/episode suffix is appended to the swapped title too."""
        self.user.title_language = "en"
        self.item.media_type = MediaTypes.SEASON.value
        self.item.season_number = 1

        self.assertEqual(
            app_tags.display_title(self.item, self.user),
            "An English Title S1",
        )

    def test_accepts_media_instance_via_item_attribute(self):
        """Test a Media-like object (with a .item attribute) resolves correctly."""
        self.user.title_language = "en"
        media = MagicMock()
        media.item = self.item

        self.assertEqual(app_tags.display_title(media, self.user), "An English Title")


class ReleaseDayTests(TestCase):
    """Tests for the compact release date used on badges."""

    def test_today_and_tomorrow(self):
        """Test the next two days read as words."""
        now = timezone.now()
        self.assertEqual(app_tags.release_day(now), "Today")
        self.assertEqual(
            app_tags.release_day(now + timezone.timedelta(days=1)),
            "Tomorrow",
        )

    def test_within_a_week_shows_weekday(self):
        """Test dates in the coming week show the short weekday."""
        date = timezone.now() + timezone.timedelta(days=3)

        self.assertEqual(
            app_tags.release_day(date),
            timezone.localtime(date).strftime("%a"),
        )

    def test_later_dates_show_day_and_month(self):
        """Test dates beyond a week show day and short month."""
        date = timezone.now() + timezone.timedelta(days=30)
        local = timezone.localtime(date)

        self.assertEqual(
            app_tags.release_day(date),
            f"{local.day} {local.strftime('%b')}",
        )

    def test_empty_value(self):
        """Test a missing date renders as an empty string."""
        self.assertEqual(app_tags.release_day(None), "")


class UnitFilterTests(TestCase):
    """Tests for the unit filters on media types without a unit."""

    def test_types_without_unit_return_empty_string(self):
        """Test TV, movies and games render no unit instead of raising."""
        for media_type in (
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.GAME.value,
        ):
            with self.subTest(media_type=media_type):
                self.assertEqual(app_tags.short_unit(media_type), "")
                self.assertEqual(app_tags.long_unit(media_type), "")

    def test_types_with_unit_keep_it(self):
        """Test seasons still render their episode unit."""
        self.assertEqual(app_tags.short_unit(MediaTypes.SEASON.value), "E")
        self.assertEqual(app_tags.long_unit(MediaTypes.SEASON.value), "Episode")


class ReadablePluralTests(TestCase):
    """Tests for media_type_readable_plural."""

    def test_series_stays_series(self):
        """Test "Anime Series" is not turned into "Anime Seriess"."""
        self.assertEqual(
            app_tags.media_type_readable_plural(MediaTypes.ANIME_SERIES.value),
            "Anime Series",
        )

    def test_regular_types_get_an_s(self):
        """Test other types keep their plural."""
        self.assertEqual(
            app_tags.media_type_readable_plural(MediaTypes.MOVIE.value),
            "Movies",
        )
        self.assertEqual(
            app_tags.media_type_readable_plural(MediaTypes.ANIME.value),
            "Anime",
        )


class ImageOrPlaceholderTests(TestCase):
    """Tests for the image_or_placeholder filter."""

    def test_missing_image_uses_local_placeholder(self):
        """Test IMG_NONE and empty values map to the local placeholder file."""
        for value in (settings.IMG_NONE, "", None):
            with self.subTest(value=value):
                self.assertTrue(
                    app_tags.image_or_placeholder(value).endswith("img/no-image.svg"),
                )

    def test_real_image_is_kept(self):
        """Test a real poster URL passes through unchanged."""
        url = "https://image.tmdb.org/t/p/w500/poster.jpg"
        self.assertEqual(app_tags.image_or_placeholder(url), url)
