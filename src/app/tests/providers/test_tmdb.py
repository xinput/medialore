from django.test import TestCase

from app.providers import tmdb


class GetTitleEnTests(TestCase):
    """Test get_title_en's extraction from a TMDB translations sub-resource."""

    def test_missing_translations_key(self):
        """Test a sub-resource with no "translations" list returns empty string."""
        self.assertEqual(tmdb.get_title_en({}), "")

    def test_empty_translations_list(self):
        """Test an empty translations list returns empty string."""
        self.assertEqual(tmdb.get_title_en({"translations": []}), "")

    def test_no_english_entry(self):
        """Test a translations list with no "en" entry returns empty string."""
        translations_response = {
            "translations": [
                {"iso_639_1": "de", "data": {"title": "Ein Deutscher Titel"}},
                {"iso_639_1": "fr", "data": {"title": "Un Titre Français"}},
            ],
        }
        self.assertEqual(tmdb.get_title_en(translations_response), "")

    def test_english_entry_with_title(self):
        """Test the English entry's "title" field (movies) is returned."""
        translations_response = {
            "translations": [
                {"iso_639_1": "de", "data": {"title": "Ein Deutscher Titel"}},
                {"iso_639_1": "en", "data": {"title": "An English Title"}},
            ],
        }
        self.assertEqual(
            tmdb.get_title_en(translations_response),
            "An English Title",
        )

    def test_english_entry_with_name_fallback(self):
        """Test the English entry's "name" field (tv/season) is used when no title."""
        translations_response = {
            "translations": [
                {"iso_639_1": "en", "data": {"name": "An English Show Name"}},
            ],
        }
        self.assertEqual(
            tmdb.get_title_en(translations_response),
            "An English Show Name",
        )

    def test_english_entry_with_blank_title_returns_empty(self):
        """Test an English entry whose title/name are both blank yields "".

        TMDB sometimes translates only the overview, leaving title blank -
        must not persist an empty string that would silently "win" over the
        real title at display time (display always falls back via `or`).
        """
        translations_response = {
            "translations": [
                {"iso_639_1": "en", "data": {"title": "", "overview": "..."}},
            ],
        }
        self.assertEqual(tmdb.get_title_en(translations_response), "")


class ProcessSeasonTitleEnTests(TestCase):
    """Test process_season's season_title_en extraction."""

    def _season_response(self):
        return {
            "name": "Season 1",
            "episodes": [],
            "poster_path": None,
            "season_number": 1,
            "overview": "",
            "vote_average": 0,
            "air_date": "",
        }

    def test_no_translations_response_defaults_to_empty(self):
        """Test process_season without a translations_response arg stays empty."""
        result = tmdb.process_season(self._season_response(), {})
        self.assertEqual(result["season_title_en"], "")

    def test_translations_response_populates_season_title_en(self):
        """Test process_season extracts season_title_en when translations given."""
        translations_response = {
            "translations": [
                {"iso_639_1": "en", "data": {"name": "Season One"}},
            ],
        }
        result = tmdb.process_season(
            self._season_response(),
            {},
            translations_response,
        )
        self.assertEqual(result["season_title_en"], "Season One")


class BackdropTests(TestCase):
    """Test backdrop URL building and season inheritance."""

    def _tv_data(self, **extra):
        return {
            "title": "T",
            "tvdb_id": None,
            "external_links": {},
            "genres": [],
            "synopsis": "s",
            **extra,
        }

    def test_get_backdrop_url_builds_w1280_url(self):
        """Test a backdrop path becomes a w1280 TMDB image URL."""
        self.assertEqual(
            tmdb.get_backdrop_url("/abc.jpg"),
            "https://image.tmdb.org/t/p/w1280/abc.jpg",
        )

    def test_get_backdrop_url_empty_for_none_and_blank(self):
        """Test a missing backdrop path yields an empty string, not IMG_NONE."""
        self.assertEqual(tmdb.get_backdrop_url(None), "")
        self.assertEqual(tmdb.get_backdrop_url(""), "")

    def test_enrich_season_copies_tv_backdrop(self):
        """Test a season takes its show's backdrop."""
        backdrop = "https://image.tmdb.org/t/p/w1280/b.jpg"
        result = tmdb.enrich_season_with_tv_data(
            {"synopsis": "x"},
            self._tv_data(backdrop=backdrop),
            1,
            1,
        )
        self.assertEqual(result["backdrop"], backdrop)

    def test_enrich_season_without_tv_backdrop(self):
        """Test show data cached before backdrops existed gives an empty backdrop."""
        result = tmdb.enrich_season_with_tv_data(
            {"synopsis": "x"},
            self._tv_data(),
            1,
            1,
        )
        self.assertEqual(result["backdrop"], "")
