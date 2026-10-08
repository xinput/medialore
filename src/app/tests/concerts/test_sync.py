"""Tests for the setlist sync after a show."""

import datetime
from unittest.mock import patch

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from app import tasks
from app.concerts import snapshot, sync
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status
from app.providers import services, setlistfm


def raw(
    artist,
    venue_id="v1",
    venue="Uber Arena",
    day="14-11-2026",
    songs=3,
    updated="2026-11-15T10:00:00.000+0000",
):
    """Build a raw setlist.fm setlist."""
    return {
        "id": f"{artist}-{venue_id}-{day}",
        "eventDate": day,
        "lastUpdated": updated,
        "url": f"https://www.setlist.fm/setlist/{artist}.html",
        "artist": {"mbid": f"mbid-{artist}", "name": artist},
        "venue": {
            "id": venue_id,
            "name": venue,
            "city": {
                "name": "Berlin",
                "country": {"code": "DE"},
                "coords": {"lat": 52.5, "long": 13.4},
            },
        },
        "sets": {"set": [{"song": [{"name": f"Song {i}"} for i in range(songs)]}]},
    }


def make_event(**fields):
    """Create a tracked-looking concert event."""
    item = Item.objects.create(
        media_id=fields.pop("media_id", "21400046"),
        source=fields.pop("source", Sources.EVENTIM.value),
        media_type=MediaTypes.CONCERT.value,
        title="koRn - EURO TOUR 2026",
        image="",
    )
    values = {
        "date": datetime.date(2026, 11, 14),
        "venue_name": "Uber Arena Berlin",
        "city": "Berlin",
        "artists": [{"name": "KoRn", "mbid": "", "headliner": True}],
    }
    values.update(fields)
    return ConcertEvent.objects.create(item=item, **values)


class IsDue(TestCase):
    """Due schedule."""

    def test_is_due_schedule(self):
        """Checks on +1, +3, +7, +14, +30 days, then never."""
        event = make_event(date=datetime.date(2026, 10, 1))
        self.assertFalse(sync.is_due(event, datetime.date(2026, 10, 1)))
        self.assertTrue(sync.is_due(event, datetime.date(2026, 10, 2)))
        event.setlists_checked_at = timezone.make_aware(
            datetime.datetime(2026, 10, 2, 4)  # noqa: DTZ001
        )
        self.assertFalse(sync.is_due(event, datetime.date(2026, 10, 3)))
        self.assertTrue(sync.is_due(event, datetime.date(2026, 10, 4)))
        event.setlists_checked_at = timezone.make_aware(
            datetime.datetime(2026, 10, 31, 4)  # noqa: DTZ001
        )
        self.assertFalse(sync.is_due(event, datetime.date(2026, 11, 30)))

    def test_is_due_uses_end_date(self):
        """Festivals count from their last day."""
        event = make_event(
            date=datetime.date(2026, 10, 1), end_date=datetime.date(2026, 10, 3)
        )
        self.assertFalse(sync.is_due(event, datetime.date(2026, 10, 3)))
        self.assertTrue(sync.is_due(event, datetime.date(2026, 10, 4)))


class SyncEvent(TestCase):
    """sync_event rules."""

    def patch(self, name, **kwargs):
        """Patch a setlistfm function for the test."""
        patcher = patch.object(setlistfm, name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def test_matches_eventim_show_and_adds_support(self):
        """Headliner match stores the venue and the whole bill."""
        self.patch("find_event", return_value=[raw("KoRn", songs=18)])
        self.patch(
            "venue_day",
            return_value=[raw("KoRn", songs=18), raw("Architects", songs=9)],
        )
        event = make_event()
        self.assertTrue(sync.sync_event(event))
        event.refresh_from_db()
        self.assertEqual(event.setlistfm_venue_id, "v1")
        self.assertEqual(event.country, "DE")
        self.assertEqual(set(event.setlists), {"KoRn", "Architects"})
        self.assertEqual(
            event.artists[-1],
            {"name": "Architects", "mbid": "mbid-Architects", "headliner": False},
        )
        self.assertIsNotNone(event.setlists_checked_at)
        self.assertIsNotNone(event.setlists_last_updated)

    def test_no_city_only_match_for_normal_show(self):
        """No act match: no city+date lookup for a normal show."""
        self.patch("find_event", return_value=[])
        festival = self.patch("festival_day")
        event = make_event()
        self.assertFalse(sync.sync_event(event))
        festival.assert_not_called()
        event.refresh_from_db()
        self.assertEqual(event.setlists, {})
        self.assertIsNotNone(event.setlists_checked_at)

    def test_last_updated_rule(self):
        """Only newer setlist.fm versions replace a stored setlist."""
        event = make_event(setlistfm_venue_id="v1")
        venue_day = self.patch(
            "venue_day",
            return_value=[raw("KoRn", songs=5, updated="2026-11-15T10:00:00.000+0000")],
        )
        sync.sync_event(event)
        venue_day.return_value = [
            raw("KoRn", songs=2, updated="2026-11-14T10:00:00.000+0000")
        ]
        self.assertFalse(sync.sync_event(event))
        event.refresh_from_db()
        self.assertEqual(len(event.setlists["KoRn"]["sets"][0]["songs"]), 5)
        venue_day.return_value = [
            raw("KoRn", songs=7, updated="2026-11-20T10:00:00.000+0000")
        ]
        self.assertTrue(sync.sync_event(event))
        event.refresh_from_db()
        self.assertEqual(len(event.setlists["KoRn"]["sets"][0]["songs"]), 7)

    def test_festival_collects_all_days_and_stages(self):
        """Every day of a festival, every stage."""
        days = []

        def day(city, iso_date):  # noqa: ARG001
            days.append(iso_date)
            api_day = setlistfm.to_api(iso_date)
            return [
                raw(f"A{iso_date}", "s1", "Utopia Stage", api_day),
                raw(f"B{iso_date}", "s2", "Orbit Stage", api_day),
            ]

        self.patch("find_event", return_value=[])
        self.patch("festival_day", side_effect=day)
        event = make_event(
            date=datetime.date(2027, 6, 4),
            end_date=datetime.date(2027, 6, 6),
            is_festival=True,
            city="Nürburg/Eifel",
        )
        sync.sync_event(event)
        event.refresh_from_db()
        self.assertEqual(days, ["2027-06-04", "2027-06-05", "2027-06-06"])
        self.assertEqual(len(event.setlists), 6)
        self.assertEqual({s["venue_id"] for s in event.setlists.values()}, {"s1", "s2"})

    def test_stage_name_marks_festival(self):
        """A matched stage venue turns the event into a festival."""
        self.patch("find_event", return_value=[raw("KoRn", "s1", "Utopia Stage")])
        festival = self.patch(
            "festival_day",
            return_value=[
                raw("KoRn", "s1", "Utopia Stage"),
                raw("X", "s2", "Orbit Stage"),
            ],
        )
        venue_day = self.patch("venue_day")
        event = make_event()
        sync.sync_event(event)
        event.refresh_from_db()
        self.assertTrue(event.is_festival)
        festival.assert_called_once()
        venue_day.assert_not_called()
        self.assertEqual(set(event.setlists), {"KoRn", "X"})

    def test_hidden_venues_skipped(self):
        """Hidden stages stay hidden after a sync."""
        self.patch("find_event", return_value=[])
        self.patch(
            "festival_day",
            return_value=[
                raw("A", "keep1", "Utopia Stage"),
                raw("B", "73dfb6c5", "Club"),
            ],
        )
        event = make_event(is_festival=True, hidden_venues=["73dfb6c5"])
        sync.sync_event(event)
        event.refresh_from_db()
        self.assertEqual(set(event.setlists), {"A"})

    def test_same_act_two_days(self):
        """An act on two festival days keeps both setlists."""

        def day(city, iso_date):  # noqa: ARG001
            return [raw("Green Day", "s1", "Utopia Stage", setlistfm.to_api(iso_date))]

        self.patch("find_event", return_value=[])
        self.patch("festival_day", side_effect=day)
        event = make_event(
            date=datetime.date(2024, 6, 7),
            end_date=datetime.date(2024, 6, 8),
            is_festival=True,
        )
        sync.sync_event(event)
        event.refresh_from_db()
        self.assertEqual(set(event.setlists), {"Green Day", "Green Day · 2024-06-08"})

    def test_provider_error_sets_checked_at(self):
        """An API error is logged, not raised, and the attempt is recorded."""
        self.patch(
            "find_event",
            side_effect=services.ProviderAPIError("setlistfm", None, "down"),
        )
        event = make_event()
        self.assertFalse(sync.sync_event(event))
        event.refresh_from_db()
        self.assertIsNotNone(event.setlists_checked_at)

    def test_tracking_festival_stage_collects_whole_day(self):
        """Tracking one stage from Past search pulls in the other stages."""
        item = Item.objects.create(
            media_id="73dfb6c5_2024-06-08",
            source=Sources.SETLISTFM.value,
            media_type=MediaTypes.CONCERT.value,
            title="Green Day @ Utopia Stage",
            image="",
        )
        metadata = {
            "concert": {
                "date": "2024-06-08",
                "venue_name": "Utopia Stage",
                "city": "Nürburg",
                "setlistfm_venue_id": "73dfb6c5",
                "artists": [{"name": "Green Day", "mbid": "", "headliner": True}],
                "setlists": {},
            }
        }
        with patch.object(sync, "sync_event") as sync_event:
            event = snapshot.save_snapshot(item, metadata)
        self.assertTrue(event.is_festival)
        sync_event.assert_called_once_with(event)


@override_settings(SETLISTFM_API="test-key")
class NightlyTask(TestCase):
    """Sync concert setlists task."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.today = timezone.localdate()

    def tracked(self, media_id, days_ago, status=Status.COMPLETED.value):
        """Create an event tracked by the user."""
        event = make_event(
            media_id=media_id, date=self.today - datetime.timedelta(days=days_ago)
        )
        Concert.objects.create(item=event.item, user=self.user, status=status)
        return event

    def test_task_syncs_only_due_events(self):
        """Due events only; future, missed and checked ones are skipped."""
        due = self.tracked("1", 2)
        self.tracked("2", -5)
        self.tracked("3", 2, status=Status.DROPPED.value)
        checked = self.tracked("4", 2)
        checked.setlists_checked_at = timezone.now()
        checked.save()
        with patch.object(sync, "sync_event", return_value=True) as sync_event:
            self.assertEqual(tasks.sync_concert_setlists(), 1)
        self.assertEqual([c.args[0].pk for c in sync_event.call_args_list], [due.pk])

    @override_settings(SETLISTFM_API="")
    def test_task_needs_key(self):
        """Without a key the task does nothing."""
        self.tracked("1", 2)
        with patch.object(sync, "sync_event") as sync_event:
            self.assertEqual(tasks.sync_concert_setlists(), 0)
        sync_event.assert_not_called()

    def test_task_continues_after_error(self):
        """An unexpected error on one event does not stop the run."""
        self.tracked("1", 2)
        self.tracked("2", 3)
        with patch.object(
            sync, "sync_event", side_effect=[requests.RequestException("boom"), True]
        ) as sync_event:
            self.assertEqual(tasks.sync_concert_setlists(), 1)
        self.assertEqual(sync_event.call_count, 2)

    def test_beat_schedule_entry(self):
        """The task runs nightly."""
        entry = settings.CELERY_BEAT_SCHEDULE["sync_concert_setlists"]
        self.assertEqual(entry["task"], "Sync concert setlists")
