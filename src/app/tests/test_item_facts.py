from django.test import SimpleTestCase

from app.item_facts import RUNTIME_MEDIA_TYPES, facts_from_metadata
from app.models import MediaTypes


class FactsFromMetadataTests(SimpleTestCase):
    """Test facts_from_metadata against real provider metadata shapes."""

    def test_tmdb_movie(self):
        """Test tmdb movie."""
        meta = {
            "genres": ["Action", "Sci-Fi"],
            "details": {"release_date": "1996-07-02", "runtime_minutes": 145},
        }
        self.assertEqual(
            facts_from_metadata(MediaTypes.MOVIE.value, meta),
            {
                "runtime_minutes": 145,
                "release_year": 1996,
                "genres": ["Action", "Sci-Fi"],
            },
        )

    def test_tmdb_season_episode_raw_runtime(self):
        """Test tmdb season episode raw runtime."""
        meta = {
            "genres": ["Drama"],
            "episodes": [
                {"episode_number": 2, "runtime": 50, "air_date": "2024-04-24"},
                {"episode_number": 3, "runtime": 42, "air_date": "2024-05-01"},
            ],
        }
        facts = facts_from_metadata(MediaTypes.EPISODE.value, meta, episode_number=3)
        self.assertEqual(facts["runtime_minutes"], 42)
        self.assertEqual(facts["release_year"], 2024)

    def test_tvdb_episode_runtime_minutes(self):
        """Test tvdb episode runtime minutes."""
        meta = {
            "genres": ["Drama"],
            "episodes": [
                {
                    "episode_number": 3,
                    "runtime_minutes": 24,
                    "air_date": "2023-01-09",
                },
            ],
        }
        facts = facts_from_metadata(
            MediaTypes.ANIME_EPISODE.value,
            meta,
            episode_number=3,
        )
        self.assertEqual(facts["runtime_minutes"], 24)
        self.assertEqual(facts["release_year"], 2023)

    def test_episode_not_found(self):
        """Test episode not found."""
        meta = {"episodes": [{"episode_number": 1, "runtime": 40}]}
        facts = facts_from_metadata(MediaTypes.EPISODE.value, meta, episode_number=9)
        self.assertIsNone(facts["runtime_minutes"])

    def test_mal_anime_runtime_per_episode(self):
        """Test mal anime runtime per episode."""
        for text, minutes in (("24 min", 24), ("1 hr 30 min", 90), ("1h 30m", 90)):
            with self.subTest(text=text):
                meta = {"details": {"runtime": text}}
                facts = facts_from_metadata(MediaTypes.ANIME.value, meta)
                self.assertEqual(facts["runtime_minutes"], minutes)

    def test_unparseable_runtime(self):
        """Test unparseable runtime."""
        meta = {"details": {"runtime": "unknown"}}
        facts = facts_from_metadata(MediaTypes.ANIME.value, meta)
        self.assertIsNone(facts["runtime_minutes"])

    def test_year_from_variants(self):
        """Test year from variants."""
        cases = (
            ({"details": {"publish_date": "2019"}}, 2019),
            ({"year": 1988}, 1988),
            ({"details": {"start_date": "2001-04-03"}}, 2001),
            ({"details": {"first_air_date": "2010-01-01"}}, 2010),
        )
        for meta, year in cases:
            with self.subTest(meta=meta):
                facts = facts_from_metadata(MediaTypes.BOOK.value, meta)
                self.assertEqual(facts["release_year"], year)

    def test_genres_normalised(self):
        """Test genres normalised."""
        raw = [{"name": "Drama"}, "Comedy", "Drama", {"name": ""}, None]
        facts = facts_from_metadata(MediaTypes.MOVIE.value, {"genres": raw})
        self.assertEqual(facts["genres"], ["Drama", "Comedy"])
        many = [f"G{i}" for i in range(15)]
        facts = facts_from_metadata(MediaTypes.MOVIE.value, {"genres": many})
        self.assertEqual(facts["genres"], many[:10])

    def test_missing_everything(self):
        """Test missing everything."""
        self.assertEqual(
            facts_from_metadata(MediaTypes.GAME.value, {}),
            {"runtime_minutes": None, "release_year": None, "genres": []},
        )

    def test_none_values_do_not_crash(self):
        """Test none values do not crash."""
        meta = {"genres": None, "details": None, "episodes": None}
        for media_type in (MediaTypes.MOVIE.value, MediaTypes.EPISODE.value):
            facts = facts_from_metadata(media_type, meta, episode_number=1)
            self.assertEqual(
                facts,
                {"runtime_minutes": None, "release_year": None, "genres": []},
            )

    def test_game_has_no_runtime(self):
        """Test game has no runtime."""
        meta = {"details": {"runtime": "2 hr"}}
        facts = facts_from_metadata(MediaTypes.GAME.value, meta)
        self.assertIsNone(facts["runtime_minutes"])

    def test_runtime_media_types(self):
        """Test runtime media types."""
        self.assertEqual(
            RUNTIME_MEDIA_TYPES,
            {"movie", "episode", "animeepisode", "anime"},
        )

    def test_episode_year_prefers_episode_air_date(self):
        """Test an episode's own air_date beats the season's first_air_date."""
        meta = {
            "details": {"first_air_date": "2010-01-01"},
            "episodes": [{"episode_number": 1, "air_date": "2012-03-04"}],
        }
        for media_type in (MediaTypes.EPISODE.value, MediaTypes.ANIME_EPISODE.value):
            with self.subTest(media_type=media_type):
                facts = facts_from_metadata(media_type, meta, episode_number=1)
                self.assertEqual(facts["release_year"], 2012)
