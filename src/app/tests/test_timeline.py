import datetime
from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from app import timeline
from app.models import MediaTypes
from app.models.queries import RecentlyWatchedEpisodeEntry


def _at(month, day, hour=20):
    return datetime.datetime(2026, month, day, hour, tzinfo=datetime.UTC)


def _movie(title, when):
    item = SimpleNamespace(media_type=MediaTypes.MOVIE.value, title=title)
    return SimpleNamespace(
        item=item, end_date=when, progressed_at=when, created_at=when
    )


def _episode(show_id, season, number, when):
    season_item = SimpleNamespace(
        media_type=MediaTypes.SEASON.value,
        source="tmdb",
        media_id=show_id,
        season_number=season,
    )
    episode = SimpleNamespace(
        end_date=when,
        item=SimpleNamespace(episode_number=number),
    )
    return RecentlyWatchedEpisodeEntry(SimpleNamespace(item=season_item), episode)


@override_settings(TIME_ZONE="Europe/Berlin")
class GroupByMonthTests(SimpleTestCase):
    """group_by_month splits a newest-first list into months."""

    def test_months_in_order_with_counts(self):
        """Each month keeps its entries; counts split movies and episodes."""
        entries = [
            _episode("1", 8, 19, _at(10, 17)),
            _movie("Independence Day", _at(10, 16)),
            _episode("1", 8, 14, _at(9, 30)),
        ]

        months = timeline.group_by_month(entries)

        self.assertEqual([month.key for month in months], ["2026-10", "2026-09"])
        october = months[0]
        self.assertEqual(october.watched_count, 2)
        self.assertEqual(october.movie_count, 1)
        self.assertEqual(october.episode_count, 1)
        self.assertEqual(october.items, entries[:2])

    def test_month_uses_local_time(self):
        """23:30 UTC on 30 Sep is already October in Berlin."""
        months = timeline.group_by_month(
            [
                _movie(
                    "Late", datetime.datetime(2026, 9, 30, 23, 30, tzinfo=datetime.UTC)
                )
            ],
        )

        self.assertEqual(months[0].key, "2026-10")


class FindMonthTests(SimpleTestCase):
    """find_month maps ?month= to a month index."""

    def setUp(self):
        """Three months with a gap in August."""
        self.months = [
            timeline.TimelineMonth(datetime.date(2026, 10, 1)),
            timeline.TimelineMonth(datetime.date(2026, 9, 1)),
            timeline.TimelineMonth(datetime.date(2026, 7, 1)),
        ]

    def test_lookups(self):
        """Exact, missing, too old, garbage and absent values."""
        self.assertEqual(timeline.find_month(self.months, "2026-09"), 1)
        self.assertEqual(timeline.find_month(self.months, "2026-08"), 2)
        self.assertEqual(timeline.find_month(self.months, "2020-01"), 2)
        self.assertEqual(timeline.find_month(self.months, "2027-01"), 0)
        self.assertEqual(timeline.find_month(self.months, "nope"), 0)
        self.assertEqual(timeline.find_month(self.months, None), 0)
        self.assertEqual(timeline.find_month([], "2026-09"), 0)


class CollapseRunsTests(SimpleTestCase):
    """collapse_runs merges back-to-back episodes of one show."""

    def test_neighbours_merge_and_others_split_runs(self):
        """A movie between episodes ends the run; one episode stays plain."""
        newest = _episode("1", 8, 19, _at(10, 17))
        oldest = _episode("1", 8, 18, _at(10, 17, 19))
        movie = _movie("Doctor Strange", _at(10, 16))
        lone = _episode("1", 8, 17, _at(10, 12))
        other_show = _episode("2", 4, 23, _at(10, 12, 18))

        collapsed = timeline.collapse_runs([newest, oldest, movie, lone, other_show])

        self.assertEqual(len(collapsed), 4)
        run = collapsed[0]
        self.assertIsInstance(run, timeline.EpisodeRun)
        self.assertEqual(run.run_count, 2)
        self.assertIs(run.run_first, oldest)
        self.assertEqual(run.last_watched_episode_number, 19)
        self.assertEqual(run.run_started_at, _at(10, 17, 19))
        self.assertEqual(collapsed[1:], [movie, lone, other_show])

    def test_run_spans_seasons(self):
        """Seasons of one show share its media_id, so a run crosses seasons."""
        collapsed = timeline.collapse_runs(
            [_episode("1", 9, 1, _at(10, 2)), _episode("1", 8, 24, _at(10, 1))],
        )

        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0].run_first.item.season_number, 8)

    def test_month_counts_every_episode_of_a_run(self):
        """A run of three counts as three watched episodes."""
        month = timeline.TimelineMonth(
            datetime.date(2026, 10, 1),
            timeline.collapse_runs(
                [_episode("1", 8, n, _at(10, 20 - n)) for n in (3, 2, 1)],
            ),
        )

        self.assertEqual(month.watched_count, 3)
        self.assertEqual(month.episode_count, 3)
