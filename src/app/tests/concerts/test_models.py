import datetime
import zoneinfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.forms import ConcertForm
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status


def make_event(**overrides):
    """Make event."""
    item = Item.objects.create(
        media_id="22147185",
        source=Sources.EVENTIM.value,
        media_type=MediaTypes.CONCERT.value,
        title="Rammstein - Europe Stadium Tour 2027",
        image="",
    )
    fields = {
        "item": item,
        "date": datetime.date(2027, 6, 4),
        "venue_name": "Turbinenhalle",
        "city": "Oberhausen",
    }
    fields.update(overrides)
    return ConcertEvent.objects.create(**fields)


class ConcertEventModel(TestCase):
    """Concert event model tests."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

    def test_concert_event_defaults(self):
        """Concert event defaults."""
        event = make_event()
        event.refresh_from_db()
        self.assertEqual(event.setlists, {})
        self.assertEqual(event.hidden_venues, [])
        self.assertTrue(event.eventim_listed)
        self.assertIsNone(event.lat)
        self.assertIsNone(event.end_date)
        self.assertEqual(event.item.concert_event, event)

    def test_starts_at_uses_time_or_2000(self):
        """Starts at uses time or 2000."""
        tz = zoneinfo.ZoneInfo(settings.TIME_ZONE)
        event = make_event(time=datetime.time(19, 0))
        self.assertEqual(
            event.starts_at(), datetime.datetime(2027, 6, 4, 19, 0, tzinfo=tz)
        )
        event.time = None
        self.assertEqual(
            event.starts_at(), datetime.datetime(2027, 6, 4, 20, 0, tzinfo=tz)
        )

    def test_completed_sets_end_date_to_event(self):
        """Completed sets end date to event."""
        event = make_event(time=datetime.time(19, 30))
        concert = Concert.objects.create(
            item=event.item, user=self.user, status=Status.PLANNING.value
        )
        concert.status = Status.COMPLETED.value
        concert.save()
        concert.refresh_from_db()
        self.assertEqual(concert.end_date, event.starts_at())

    def test_completed_keeps_explicit_end_date(self):
        """Completed keeps explicit end date."""
        event = make_event()
        chosen = datetime.datetime(2027, 6, 5, 1, 0, tzinfo=datetime.UTC)
        concert = Concert.objects.create(
            item=event.item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=chosen,
        )
        concert.refresh_from_db()
        self.assertEqual(concert.end_date, chosen)

    def test_concert_form_status_choices(self):
        """Concert form status choices."""
        choices = [c[0] for c in ConcertForm().fields["status"].choices]
        self.assertEqual(
            choices,
            [Status.PLANNING.value, Status.COMPLETED.value, Status.DROPPED.value],
        )

    def test_media_type_url_converter_accepts_concert(self):
        """Media type url converter accepts concert."""
        url = reverse(
            "media_details",
            kwargs={
                "source": "eventim",
                "media_type": "concert",
                "media_id": "22147185",
                "title": "x",
            },
        )
        self.assertIn("/concert/", url)


class ConcertFormTiming(TestCase):
    """Status choices and date prefill follow the event."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(
            username="t",
            password="12345",  # noqa: S106
        )

    def test_past_event_prefills_dates_and_only_completed(self):
        """Past: Completed only, start at the show, end 23:00 that day."""
        form = ConcertForm(concert={"date": "2025-06-05", "time": "19:30"})
        self.assertEqual(
            [c[0] for c in form.fields["status"].choices], [Status.COMPLETED.value]
        )
        self.assertEqual(form.initial["status"], Status.COMPLETED.value)
        tz = zoneinfo.ZoneInfo(settings.TIME_ZONE)
        self.assertEqual(
            form.initial["start_date"], datetime.datetime(2025, 6, 5, 19, 30, tzinfo=tz)
        )
        self.assertEqual(
            form.initial["end_date"], datetime.datetime(2025, 6, 5, 23, 0, tzinfo=tz)
        )
        self.assertNotIn("progress", form.fields)

    def test_past_festival_ends_on_last_day_default_time(self):
        """Without a time the show starts at 20:00; end is the last day."""
        form = ConcertForm(concert={"date": "2025-06-05", "end_date": "2025-06-07"})
        self.assertEqual(form.initial["start_date"].hour, 20)
        self.assertEqual(form.initial["end_date"].date(), datetime.date(2025, 6, 7))

    def test_upcoming_event_only_planning_without_dates(self):
        """Upcoming: Planning only, no dates."""
        day = (timezone.localdate() + datetime.timedelta(days=30)).isoformat()
        form = ConcertForm(concert={"date": day})
        self.assertEqual(
            [c[0] for c in form.fields["status"].choices], [Status.PLANNING.value]
        )
        self.assertNotIn("start_date", form.initial)

    def test_existing_dropped_keeps_its_status(self):
        """A concert answered "No" in "Did you go?" can still be edited."""
        event = make_event(date=datetime.date(2025, 1, 1))
        concert = Concert.objects.create(
            item=event.item, user=self.user, status=Status.DROPPED.value
        )
        form = ConcertForm(instance=concert)
        self.assertEqual(
            [c[0] for c in form.fields["status"].choices],
            [Status.COMPLETED.value, Status.DROPPED.value],
        )

    def test_save_rejects_planning_for_past_event(self):
        """The POST is validated against the same choices."""
        event = make_event(date=datetime.date(2025, 1, 1))
        concert = Concert(item=event.item, user=self.user)
        form = ConcertForm(
            {
                "status": Status.PLANNING.value,
                "media_id": "1",
                "source": "eventim",
                "media_type": "concert",
            },
            instance=concert,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("status", form.errors)
