"""Tests for concert metadata snapshots and the track flow."""

import copy
import datetime
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app import tracking
from app.concerts import snapshot
from app.models import ConcertEvent, Item, MediaTypes, Sources, Status
from app.providers import eventim, services, setlistfm


def eventim_metadata(date="2027-06-04"):
    """Return Eventim-shaped concert metadata."""
    return {
        "media_id": "22147185",
        "source": Sources.EVENTIM.value,
        "media_type": MediaTypes.CONCERT.value,
        "source_url": "https://www.eventim.de/event/x-22147185/",
        "title": "koRn - EURO TOUR 2026",
        "image": "https://www.eventim.de/obj/mam/x_222x222.jpg",
        "max_progress": None,
        "synopsis": "",
        "genres": [],
        "score": None,
        "score_count": None,
        "details": {},
        "concert": {
            "date": date,
            "time": "19:00",
            "end_date": None,
            "venue_name": "Uber Arena",
            "city": "Berlin",
            "country": "",
            "lat": 52.5,
            "lon": 13.44,
            "setlistfm_venue_id": "",
            "artists": [{"name": "KoRn", "mbid": "", "headliner": True}],
            "tour_name": "",
            "ticket_url": "https://www.eventim.de/event/x-22147185/",
            "poster_source_url": "https://www.eventim.de/obj/mam/x_222x222.jpg",
            "is_festival": False,
            "info": "",
            "setlists": {},
        },
    }


def setlistfm_metadata():
    """Return setlist.fm-shaped concert metadata."""
    data = eventim_metadata(date="2024-07-31")
    data.update(
        media_id="4bd78fbe_2024-07-31",
        source=Sources.SETLISTFM.value,
        title="Rammstein @ Veltins-Arena",
        image=settings.IMG_NONE,
    )
    data["concert"].update(
        time=None,
        ticket_url="",
        poster_source_url="",
        setlistfm_venue_id="4bd78fbe",
        setlists={"Rammstein": {"setlist_id": "1", "sets": []}},
    )
    return data


class SnapshotTests(TestCase):
    """Snapshot and track flow tests."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="a", password="x")  # noqa: S106
        self.other = user_model.objects.create_user(username="b", password="x")  # noqa: S106
        patcher = patch.object(
            snapshot, "download_poster", side_effect=self.fake_download
        )
        self.download = patcher.start()
        self.addCleanup(patcher.stop)
        self.poster_ok = True

    def fake_download(self, item, url):  # noqa: ARG002
        """Pretend to store the poster."""
        return f"{item.pk}.webp" if self.poster_ok else ""

    def track(self, user, metadata):
        """Track a concert the way media_save does."""
        provider = eventim if metadata["source"] == "eventim" else setlistfm
        name = "product" if provider is eventim else "event"
        with patch.object(provider, name, return_value=copy.deepcopy(metadata)):
            media = tracking.new_media_instance(
                user,
                media_type=MediaTypes.CONCERT.value,
                media_id=metadata["media_id"],
                source=metadata["source"],
            )
        media.save()
        return media

    def test_track_eventim_creates_snapshot_and_poster(self):
        """Tracking stores the event and its poster."""
        media = self.track(self.user, eventim_metadata())
        event = ConcertEvent.objects.get()
        self.assertEqual(event.item, media.item)
        self.assertEqual(event.date, datetime.date(2027, 6, 4))
        self.assertEqual(event.time, datetime.time(19, 0))
        self.assertEqual(event.poster, f"{media.item.pk}.webp")
        media.item.refresh_from_db()
        self.assertEqual(media.item.image, f"/media/concerts/{media.item.pk}.webp")

    def test_get_media_metadata_reads_snapshot(self):
        """After tracking, metadata comes from the snapshot, not Eventim."""
        self.track(self.user, eventim_metadata())
        cache.clear()
        with patch.object(eventim, "product") as product:
            data = services.get_media_metadata("concert", "22147185", "eventim")
        product.assert_not_called()
        self.assertEqual(data["concert"]["venue_name"], "Uber Arena")
        self.assertEqual(data["concert"]["date"], "2027-06-04")
        self.assertEqual(data["concert"]["time"], "19:00")
        self.assertTrue(data["image"].endswith(".webp"))
        self.assertEqual(data["title"], "koRn - EURO TOUR 2026")

    def test_get_media_metadata_untracked_eventim_cache_miss(self):
        """An old link to an untracked Eventim show is a 404, not a 500."""
        with self.assertRaises(services.ProviderAPIError):
            services.get_media_metadata("concert", "99999999", "eventim")
        self.client.force_login(self.user)
        url = reverse(
            "media_details",
            kwargs={
                "source": "eventim",
                "media_type": "concert",
                "media_id": "99999999",
                "title": "x",
            },
        )
        with patch.object(eventim, "find_product", return_value=None) as find:
            self.assertEqual(self.client.get(url).status_code, 404)
        find.assert_called_once_with("99999999", "x")

    def test_track_setlistfm_keeps_setlists(self):
        """setlist.fm tracks keep their setlists and have no poster."""
        self.track(self.user, setlistfm_metadata())
        event = ConcertEvent.objects.get()
        self.assertIn("Rammstein", event.setlists)
        self.assertEqual(event.poster, "")
        self.download.assert_not_called()

    def test_second_user_reuses_snapshot(self):
        """Two users share one snapshot and one poster download."""
        self.track(self.user, eventim_metadata())
        self.track(self.other, eventim_metadata())
        self.assertEqual(ConcertEvent.objects.count(), 1)
        self.assertEqual(self.download.call_count, 1)
        item = Item.objects.get(media_type="concert")
        self.assertTrue(item.image.endswith(".webp"))

    def test_poster_failure_keeps_source_url(self):
        """A failed download keeps the source URL and shows no image."""
        self.poster_ok = False
        media = self.track(self.user, eventim_metadata())
        event = ConcertEvent.objects.get()
        self.assertEqual(event.poster, "")
        self.assertTrue(event.poster_source_url.startswith("https://www.eventim.de/"))
        media.item.refresh_from_db()
        self.assertEqual(media.item.image, settings.IMG_NONE)


class TrackModalStatus(TestCase):
    """Default status in the track modal."""

    def setUp(self):
        """Set up test data."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)

    def modal_status(self, metadata):
        """Return the selected status option of the track modal."""
        provider = eventim if metadata["source"] == "eventim" else setlistfm
        name = "product" if provider is eventim else "event"
        url = reverse(
            "track_modal",
            kwargs={
                "source": metadata["source"],
                "media_type": "concert",
                "media_id": metadata["media_id"],
            },
        )
        with patch.object(provider, name, return_value=metadata):
            response = self.client.get(url, {"return_url": "/"})
        return response.context["form"].initial.get("status")

    def test_future_event_defaults_to_planning(self):
        """Upcoming shows start as Planning."""
        self.assertEqual(self.modal_status(eventim_metadata()), Status.PLANNING.value)

    def test_past_event_defaults_to_completed(self):
        """Past shows start as Completed."""
        self.assertEqual(
            self.modal_status(setlistfm_metadata()), Status.COMPLETED.value
        )
