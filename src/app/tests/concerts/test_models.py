import datetime
import zoneinfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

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
