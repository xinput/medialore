"""Tests for concert actions on the detail page and home."""

import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.concerts import artwork, sync
from app.concerts.access import SHARED_EDIT_DENIED, can_edit_shared
from app.models import Concert, ConcertEvent, Status
from app.tests.concerts.test_details_view import SETLISTS
from app.tests.concerts.test_sync import make_event


def stage_setlist(artist, day, venue_id, venue):
    """Return a stored festival setlist."""
    return {
        "setlist_id": f"{artist}{day}",
        "url": f"https://www.setlist.fm/{artist}.html",
        "tour": "",
        "date": day,
        "venue_id": venue_id,
        "venue_name": venue,
        "last_updated": "",
        "sets": [
            {
                "name": "",
                "encore": 0,
                "songs": [
                    {
                        "name": "Song",
                        "cover": None,
                        "with": None,
                        "tape": False,
                        "info": "",
                    }
                ],
            }
        ],
    }


class ConcertActions(TestCase):
    """Refresh, hide stage."""

    def setUp(self):
        """Set up test data."""
        users = get_user_model().objects
        self.user = users.create_user(username="a", password="x")  # noqa: S106
        self.other = users.create_user(username="b", password="x")  # noqa: S106
        self.client.force_login(self.user)
        self.event = make_event(date=datetime.date(2024, 7, 31), setlists={})
        self.concert = Concert.objects.create(
            item=self.event.item, user=self.user, status=Status.COMPLETED.value
        )

    def post(self, name, data=None, user=None):
        """POST to a concert action as a user."""
        if user:
            self.client.force_login(user)
        return self.client.post(
            reverse(name, args=[self.event.item.pk]), data or {}, HTTP_REFERER="/"
        )

    def messages(self, response):
        """Return message texts of a response."""
        return [str(m) for m in get_messages(response.wsgi_request)]

    def test_refresh_runs_sync(self):
        """Refresh calls the sync and reports the result."""
        with patch.object(sync, "sync_event", return_value=True) as sync_event:
            response = self.post("concert_refresh")
        sync_event.assert_called_once()
        self.assertIn("Setlist updated", self.messages(response))

    def test_refresh_without_result(self):
        """No setlist found says so."""
        with patch.object(sync, "sync_event", return_value=False):
            response = self.post("concert_refresh")
        self.assertIn("No setlist on setlist.fm yet", self.messages(response))

    def test_refresh_rate_limited(self):
        """A second refresh within 5 minutes makes no API call."""
        self.event.setlists_checked_at = timezone.now() - datetime.timedelta(minutes=2)
        self.event.save()
        with patch.object(sync, "sync_event") as sync_event:
            response = self.post("concert_refresh")
        sync_event.assert_not_called()
        self.assertIn("Setlist was refreshed a moment ago", self.messages(response))

    def test_refresh_requires_tracking(self):
        """Users who do not track the concert get a 404."""
        with patch.object(sync, "sync_event") as sync_event:
            response = self.post("concert_refresh", user=self.other)
        self.assertEqual(response.status_code, 404)
        sync_event.assert_not_called()

    def test_hide_stage(self):
        """Hiding a stage removes its setlists and remembers it."""
        self.event.setlists = {
            "A": stage_setlist("A", "2024-07-31", "s1", "Utopia Stage"),
            "B": stage_setlist("B", "2024-07-31", "s2", "Club"),
        }
        self.event.is_festival = True
        self.event.save()
        self.post("concert_hide_stage", {"venue_id": "s2"})
        self.event.refresh_from_db()
        self.assertEqual(set(self.event.setlists), {"A"})
        self.assertEqual(self.event.hidden_venues, ["s2"])

    def test_hide_stage_requires_tracking(self):
        """Users who do not track the concert get a 404."""
        response = self.post("concert_hide_stage", {"venue_id": "s2"}, user=self.other)
        self.assertEqual(response.status_code, 404)

    def track_as_other(self):
        """Let the second user track the same concert."""
        Concert.objects.create(
            item=self.event.item, user=self.other, status=Status.COMPLETED.value
        )

    def test_hide_stage_refused_when_shared(self):
        """A stage cannot be hidden for everyone while others track the concert."""
        self.event.setlists = {"B": stage_setlist("B", "2024-07-31", "s2", "Club")}
        self.event.save()
        self.track_as_other()
        response = self.post("concert_hide_stage", {"venue_id": "s2"})
        self.event.refresh_from_db()
        self.assertEqual(set(self.event.setlists), {"B"})
        self.assertIn(SHARED_EDIT_DENIED, self.messages(response))

    def test_poster_pick_refused_when_shared(self):
        """One user's poster pick does not replace everyone's poster."""
        self.track_as_other()
        with patch.object(artwork, "store_choice") as store_choice:
            response = self.post(
                "concert_poster_pick", {"url": "https://example.com/p.jpg"}
            )
        store_choice.assert_not_called()
        self.assertIn(SHARED_EDIT_DENIED, self.messages(response))

    def test_superuser_may_edit_shared(self):
        """The administrator can still fix a shared concert."""
        self.track_as_other()
        self.user.is_superuser = True
        self.user.save()
        self.assertTrue(can_edit_shared(self.user, self.event.item_id))
        self.assertFalse(can_edit_shared(self.other, self.event.item_id))

    def detail(self):
        """Fetch the detail page of the test concert."""
        item = self.event.item
        return self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": item.source,
                    "media_type": "concert",
                    "media_id": item.media_id,
                    "title": "x",
                },
            )
        )

    def test_festival_layout(self):
        """Festival setlists are grouped by day and stage."""
        self.event.is_festival = True
        self.event.end_date = datetime.date(2024, 8, 1)
        self.event.setlists = {
            "A": stage_setlist("A", "2024-07-31", "s1", "Utopia Stage"),
            "B": stage_setlist("B", "2024-07-31", "s2", "Orbit Stage"),
            "C": stage_setlist("C", "2024-08-01", "s1", "Utopia Stage"),
        }
        self.event.save()
        response = self.detail()
        content = response.content.decode()
        self.assertIn("Wed, 2024-07-31", content)
        self.assertIn("Thu, 2024-08-01", content)
        self.assertIn("Orbit Stage", content)
        self.assertEqual(content.count("Not part of this event"), 3)
        days = response.context["concert"]["festival_days"]
        self.assertEqual([d["date"] for d in days], ["2024-07-31", "2024-08-01"])
        self.assertEqual(
            [s["venue_name"] for s in days[0]["stages"]],
            ["Orbit Stage", "Utopia Stage"],
        )

    def test_refresh_button_only_past(self):
        """Refresh only for past concerts."""
        self.assertContains(self.detail(), "Refresh setlist")
        ConcertEvent.objects.update(
            date=timezone.localdate() + datetime.timedelta(days=10)
        )
        self.assertNotContains(self.detail(), "Refresh setlist")

    def test_single_show_keeps_flat_setlists(self):
        """Normal shows have no festival grouping."""
        self.event.setlists = SETLISTS
        self.event.save()
        response = self.detail()
        self.assertEqual(response.context["concert"]["festival_days"], [])
        self.assertNotContains(response, "Not part of this event")


class Attendance(TestCase):
    """Did you go prompt."""

    def setUp(self):
        """Set up test data."""
        users = get_user_model().objects
        self.user = users.create_user(username="a", password="x")  # noqa: S106
        self.other = users.create_user(username="b", password="x")  # noqa: S106
        self.client.force_login(self.user)
        self.event = make_event(
            date=datetime.date(2024, 7, 31), time=datetime.time(19, 30)
        )
        self.concert = Concert.objects.create(
            item=self.event.item, user=self.user, status=Status.PLANNING.value
        )

    def answer(self, attended, concert=None):
        """Answer the prompt."""
        concert = concert or self.concert
        return self.client.post(
            reverse("concert_attendance", args=[concert.pk]), {"attended": attended}
        )

    def test_attended_sets_completed_with_event_date(self):
        """Attended: Completed, dated to the show."""
        self.answer("yes")
        self.concert.refresh_from_db()
        self.assertEqual(self.concert.status, Status.COMPLETED.value)
        self.assertEqual(self.concert.end_date, self.event.starts_at())

    def test_missed_sets_dropped(self):
        """Missed: Dropped."""
        self.answer("no")
        self.concert.refresh_from_db()
        self.assertEqual(self.concert.status, Status.DROPPED.value)

    def test_attendance_requires_owner(self):
        """Another user's concert is a 404."""
        theirs = Concert.objects.create(
            item=self.event.item, user=self.other, status=Status.PLANNING.value
        )
        self.assertEqual(self.answer("yes", theirs).status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.status, Status.PLANNING.value)

    def test_prompt_on_detail_and_home(self):
        """Past Planning concerts are asked about on detail and home."""
        item = self.event.item
        detail = reverse(
            "media_details",
            kwargs={
                "source": item.source,
                "media_type": "concert",
                "media_id": item.media_id,
                "title": "x",
            },
        )
        self.assertContains(self.client.get(detail), "Did you go?")
        self.assertContains(self.client.get(reverse("home")), "Did you go?")
        self.concert.status = Status.COMPLETED.value
        self.concert.save()
        self.assertNotContains(self.client.get(detail), "Did you go?")
        self.assertNotContains(self.client.get(reverse("home")), "Did you go?")

    def test_no_prompt_for_future(self):
        """Upcoming Planning concerts are not asked about."""
        ConcertEvent.objects.update(
            date=timezone.localdate() + datetime.timedelta(days=3)
        )
        self.assertNotContains(self.client.get(reverse("home")), "Did you go?")
