"""Tests for the concert detail page."""

import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import ConcertEvent, Item, MediaTypes, Sources

SETLISTS = {
    "Rammstein": {
        "setlist_id": "63de4613",
        "url": "https://www.setlist.fm/setlist/rammstein/2024/x.html",
        "tour": "Stadium Tour",
        "date": "2024-07-31",
        "venue_id": "4bd78fbe",
        "venue_name": "Veltins-Arena",
        "last_updated": "",
        "sets": [
            {
                "name": "",
                "encore": 0,
                "songs": [
                    {
                        "name": "Music for the Royal Fireworks",
                        "cover": "George Frideric Handel",
                        "with": None,
                        "tape": True,
                        "info": "",
                    },
                    {
                        "name": "Ramm 4",
                        "cover": None,
                        "with": None,
                        "tape": False,
                        "info": "",
                    },
                ],
            },
            {
                "name": "",
                "encore": 1,
                "songs": [
                    {
                        "name": "Engel",
                        "cover": None,
                        "with": "ABÉLARD",
                        "tape": False,
                        "info": "Piano version; performed on B-Stage",
                    }
                ],
            },
        ],
    },
    "ABÉLARD": {
        "setlist_id": "2",
        "url": "https://www.setlist.fm/setlist/abelard/2024/y.html",
        "tour": "",
        "date": "2024-07-31",
        "venue_id": "4bd78fbe",
        "venue_name": "Veltins-Arena",
        "last_updated": "",
        "sets": [
            {
                "name": "",
                "encore": 0,
                "songs": [
                    {
                        "name": "Sonne",
                        "cover": "Rammstein",
                        "with": None,
                        "tape": False,
                        "info": "",
                    }
                ],
            }
        ],
    },
}


class ConcertDetailPage(TestCase):
    """Detail page rendering from the snapshot."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def make(self, source=Sources.SETLISTFM.value, **fields):
        """Create a concert item with its snapshot."""
        media_id = (
            "4bd78fbe_2024-07-31" if source == Sources.SETLISTFM.value else "22147185"
        )
        item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.CONCERT.value,
            title="Rammstein @ Veltins-Arena",
            image="",
        )
        values = {
            "date": datetime.date(2024, 7, 31),
            "venue_name": "Veltins-Arena",
            "city": "Gelsenkirchen",
            "country": "DE",
            "lat": 51.55,
            "lon": 7.07,
            "artists": [
                {"name": "Rammstein", "mbid": "", "headliner": True},
                {"name": "ABÉLARD", "mbid": "", "headliner": False},
            ],
            "setlists": SETLISTS,
        }
        values.update(fields)
        ConcertEvent.objects.create(item=item, **values)
        return item

    def page(self, item):
        """Fetch the detail page of an item."""
        url = reverse(
            "media_details",
            kwargs={
                "source": item.source,
                "media_type": "concert",
                "media_id": item.media_id,
                "title": "x",
            },
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response

    def test_shows_date_venue_and_lineup(self):
        """Date with weekday, venue, city and the headliner first."""
        content = self.page(self.make()).content.decode()
        self.assertIn("Wed, 31 Jul 2024", content)
        self.assertIn("Veltins-Arena", content)
        self.assertIn("Gelsenkirchen", content)
        self.assertLess(content.index("Rammstein</"), content.index("ABÉLARD</"))

    def test_osm_link_only_with_coords(self):
        """Map link needs coordinates."""
        response = self.page(self.make())
        self.assertContains(
            response, "https://www.openstreetmap.org/?mlat=51.55&amp;mlon=7.07"
        )
        ConcertEvent.objects.all().delete()
        Item.objects.all().delete()
        response = self.page(self.make(lat=None, lon=None))
        self.assertNotContains(response, "openstreetmap.org")

    def test_setlist_rendering(self):
        """Encores, covers, guests, tapes and attribution."""
        response = self.page(self.make())
        self.assertContains(response, "Encore 1")
        self.assertContains(response, "(George Frideric Handel cover)")
        self.assertContains(response, "(with ABÉLARD)")
        self.assertContains(response, ">tape<")
        self.assertContains(response, "Piano version; performed on B-Stage")
        self.assertContains(response, "Setlist from setlist.fm")
        self.assertContains(response, SETLISTS["Rammstein"]["url"])

    def test_empty_setlist_message(self):
        """Past show without setlists says so."""
        response = self.page(self.make(setlists={}))
        self.assertContains(response, "Setlist not on setlist.fm yet")

    def test_tickets_button_only_upcoming(self):
        """Tickets link only for upcoming shows."""
        future = timezone.localdate() + datetime.timedelta(days=30)
        item = self.make(
            source=Sources.EVENTIM.value,
            date=future,
            ticket_url="https://www.eventim.de/event/x-22147185/",
            setlists={},
        )
        response = self.page(item)
        self.assertContains(response, ">Tickets<")
        self.assertNotContains(response, "Setlist not on setlist.fm yet")
        ConcertEvent.objects.update(date=datetime.date(2024, 7, 31))
        response = self.page(item)
        self.assertNotContains(response, ">Tickets<")

    def test_poster_placeholder(self):
        """No poster: local placeholder, no blurred backdrop."""
        response = self.page(self.make())
        self.assertContains(response, "img/no-image.svg")
        self.assertNotContains(response, "blur-2xl")

    def test_details_card(self):
        """Venue and city show in the details card, not "No details"."""
        response = self.page(self.make())
        self.assertNotContains(response, "No details available")
        self.assertEqual(response.context["media"]["details"]["venue"], "Veltins-Arena")

    def test_no_streaming_box(self):
        """Concerts have no streaming providers section."""
        self.user.watch_provider_region = "UNSET"
        self.user.save()
        response = self.page(self.make())
        self.assertNotContains(response, ">Streaming<")
