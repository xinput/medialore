"""Tests for finding posters of concerts that came without one."""

import datetime
import importlib
import io
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from app import tasks
from app.concerts import artwork, posters
from app.models import Concert, ConcertEvent, Item, MediaTypes, Sources, Status
from app.tests.concerts.test_models import make_event
from app.tests.concerts.test_posters import PosterTestCase, jpeg_bytes, response

DEGOOG = "https://search.example"
PROXY = "/api/proxy/image?url=https%3A%2F%2Fimg.example%2F{name}.jpg&sig=abc"
EVENTIM_POSTER = "https://www.eventim.de/obj/mam/x_222x222.jpg"
DEEZER_PIC = (
    "https://cdn-images.dzcdn.net/images/artist/f2bc249c/1000x1000-000000-80-0-0.jpg"
)


def hit(title, name="a", page="https://blog.example/post"):
    """Return one degoog image result."""
    return {
        "title": title,
        "url": page,
        "imageUrl": PROXY.format(name=name),
        "thumbnail": PROXY.format(name=f"{name}-thumb"),
    }


def json_response(data):
    """Return a fake JSON response."""
    resp = MagicMock()
    resp.json.return_value = data
    return resp


def imported_event(**overrides):
    """Return a setlist.fm-like event without a poster."""
    fields = {
        "date": datetime.date(2023, 11, 21),
        "venue_name": "Palladium",
        "city": "Cologne",
        "tour_name": "BABYMETAL WORLD TOUR 2023",
        "artists": [
            {"name": "Wargasm", "headliner": False},
            {"name": "BABYMETAL", "headliner": True},
        ],
    }
    fields.update(overrides)
    return make_event(**fields)


@override_settings(DEGOOG_URL=DEGOOG)
class Candidates(PosterTestCase):
    """Search queries and scoring."""

    def search(self, event, hits):
        """Run search_candidates with fake degoog results."""
        with patch.object(
            artwork.requests, "get", return_value=json_response({"results": hits})
        ) as get:
            return artwork.search_candidates(event), get

    def test_queries_use_headliner_tour_and_city(self):
        """The tour query comes first, then the city and year."""
        event = imported_event()
        self.assertEqual(
            artwork.queries(event),
            [
                '"BABYMETAL" BABYMETAL WORLD TOUR 2023 2023 poster',
                '"BABYMETAL" Cologne 2023 poster',
            ],
        )
        event.tour_name = ""
        self.assertEqual(artwork.queries(event), ['"BABYMETAL" Cologne 2023 poster'])

    def test_drops_merch_shops_and_other_acts(self):
        """Hits without the act, merch and shop listings are no candidates."""
        event = imported_event()
        candidates, _ = self.search(
            event,
            [
                hit("Ghost Poster", "ghost"),
                hit("BABYMETAL World Tour 2023 T-Shirt", "shirt"),
                hit("BABYMETAL poster", "shop", "https://www.etsy.com/listing/1"),
                hit("BABYMETAL / WARGASM - Köln, Palladium (21.11.2023)", "ok"),
            ],
        )
        self.assertEqual([c["title"][:9] for c in candidates], ["BABYMETAL"])
        self.assertEqual(candidates[0]["image_url"], DEGOOG + PROXY.format(name="ok"))
        self.assertEqual(
            candidates[0]["thumbnail"], DEGOOG + PROXY.format(name="ok-thumb")
        )

    def test_ranks_specific_hits_first(self):
        """Year, venue and poster words raise the score."""
        event = imported_event()
        candidates, _ = self.search(
            event,
            [
                hit("BABYMETAL live", "live"),
                hit("BABYMETAL Palladium 2023 poster", "best"),
            ],
        )
        self.assertEqual(candidates[0]["image_url"], DEGOOG + PROXY.format(name="best"))
        self.assertTrue(artwork.is_confident(event, candidates[0]))
        self.assertFalse(artwork.is_confident(event, candidates[1]))

    def test_mismatched_full_image_uses_thumbnail(self):
        """Degoog paired this thumbnail with a Billy Joel image: keep what is shown."""
        brave = (
            "https://imgs.search.brave.com/9Kf7/rs:fit:500:0:1:0/g:ce/"
            "aHR0cHM6Ly91c2Vy/Y29udGVudC5vbmUv/d3Avd3d3LnBhcmFu/b3lkLW1hZ2F6aW4u/"
            "ZGUvd3AtY29udGVu/dC91cGxvYWRzLzIw/MjYvMDUvb3VyLW1p/cmFnZS1mcmFjdHVy/"
            "ZWQtbWluZHMtdG91/ci0yMDI3LXBhcmFu/b3lkLWpwZy53ZWJw"
        )
        thumb = f"/api/proxy/image?url={quote(brave, safe='')}&sig=t"
        joel = "https://www.prints4u.net/wp-content/uploads/2024/03/Billy-Joel-008.jpg"
        wrong = hit("BABYMETAL 2023 Cologne poster")
        wrong["imageUrl"] = f"/api/proxy/image?url={quote(joel, safe='')}&sig=j"
        wrong["thumbnail"] = thumb
        right = hit("BABYMETAL 2023 Palladium poster", "ok")
        source = (
            "https://usercontent.one/wp/www.paranoyd-magazin.de/wp-content/uploads/"
            "2026/05/our-mirage-fractured-minds-tour-2027-paranoyd-jpg.webp"
        )
        right["imageUrl"] = f"/api/proxy/image?url={quote(source, safe='')}&sig=s"
        right["thumbnail"] = thumb
        event = imported_event()
        candidates, _ = self.search(event, [wrong])
        self.assertEqual(candidates[0]["image_url"], DEGOOG + thumb)
        candidates, _ = self.search(event, [right])
        self.assertEqual(candidates[0]["image_url"], DEGOOG + right["imageUrl"])
        self.assertEqual(candidates[0]["thumbnail"], DEGOOG + thumb)

    def test_skips_foreign_image_urls(self):
        """Only images behind the degoog proxy are offered."""
        bad = hit("BABYMETAL 2023 Cologne poster")
        bad["imageUrl"] = "https://img.example/x.jpg"
        candidates, _ = self.search(imported_event(), [bad])
        self.assertEqual(candidates, [])

    @override_settings(DEGOOG_URL="")
    def test_disabled_without_degoog(self):
        """No degoog URL means no web search."""
        candidates, get = self.search(imported_event(), [hit("BABYMETAL 2023")])
        self.assertEqual(candidates, [])
        get.assert_not_called()


class ArtistPicture(PosterTestCase):
    """Deezer artist pictures."""

    def picture(self, data):
        """Run artist_picture with a fake Deezer answer."""
        with patch.object(
            artwork.requests, "get", return_value=json_response({"data": data})
        ):
            return artwork.artist_picture("Architects")

    def test_exact_name_with_most_fans(self):
        """Same-named acts: the one with most fans wins; others are ignored."""
        url = self.picture(
            [
                {"name": "Architects", "nb_fan": 52, "picture_xl": "small"},
                {"name": "Architects", "nb_fan": 223589, "picture_xl": DEEZER_PIC},
                {"name": "Architects of Ascension", "nb_fan": 999999},
            ]
        )
        self.assertEqual(url, DEEZER_PIC)

    def test_no_match_or_placeholder(self):
        """Unknown acts and Deezer's empty placeholder give no picture."""
        self.assertEqual(self.picture([{"name": "Other", "nb_fan": 1}]), "")
        placeholder = "https://cdn-images.dzcdn.net/images/artist//1000x1000.jpg"
        self.assertEqual(
            self.picture([{"name": "Architects", "picture_xl": placeholder}]), ""
        )


@override_settings(DEGOOG_URL=DEGOOG)
class FindPoster(PosterTestCase):
    """find_poster picks a confident hit, else the artist picture."""

    def setUp(self):
        """Set up test data."""
        super().setUp()
        self.event = imported_event()

    def run_find(self, hits, image_size=(300, 420), deezer=None):
        """Run find_poster with fake search, Deezer and image responses."""

        def fake_get(url, **kwargs):  # noqa: ARG001
            if url.endswith("/api/search"):
                return json_response({"results": hits})
            if url == artwork.DEEZER_SEARCH_URL:
                return json_response({"data": deezer or []})
            return response(jpeg_bytes(image_size))

        with (
            patch.object(artwork.requests, "get", side_effect=fake_get),
            patch.object(posters.requests, "get", side_effect=fake_get) as download,
        ):
            stored = artwork.find_poster(self.event)
        self.event.refresh_from_db()
        self.event.item.refresh_from_db()
        return stored, download

    def test_confident_hit_is_stored(self):
        """A hit naming act, year and venue becomes the poster."""
        stored, download = self.run_find([hit("BABYMETAL Palladium 2023 poster")])
        self.assertTrue(stored)
        self.assertEqual(self.event.poster, f"{self.event.item.pk}.webp")
        self.assertTrue(self.event.item.image.startswith("/media/concerts/"))
        self.assertIsNotNone(self.event.poster_searched_at)
        self.assertEqual(download.call_args.args[0], DEGOOG + PROXY.format(name="a"))

    def test_landscape_hit_falls_back_to_artist(self):
        """Wide images are photos, not posters: the artist picture is used."""
        deezer = [{"name": "BABYMETAL", "nb_fan": 1, "picture_xl": DEEZER_PIC}]
        stored, download = self.run_find(
            [hit("BABYMETAL Palladium 2023 poster")],
            image_size=(800, 400),
            deezer=deezer,
        )
        self.assertTrue(stored)
        self.assertEqual(download.call_args.args[0], DEEZER_PIC)

    def test_vague_hit_is_not_auto_picked(self):
        """A hit without year or place is only offered, never auto-picked."""
        stored, _ = self.run_find([hit("BABYMETAL poster")])
        self.assertFalse(stored)
        self.assertEqual(self.event.poster, "")
        self.assertIsNotNone(self.event.poster_searched_at)

    def test_task_searches_each_event_once(self):
        """The nightly task skips searched events and Eventim posters."""
        item = Item.objects.create(
            media_id="other",
            source=Sources.EVENTIM.value,
            media_type=MediaTypes.CONCERT.value,
            title="Eventim show",
            image="",
        )
        ConcertEvent.objects.create(
            item=item,
            date=datetime.date(2027, 1, 1),
            venue_name="Hall",
            city="Köln",
            poster_source_url=EVENTIM_POSTER,
        )
        with patch.object(artwork, "find_poster", return_value=True) as find:
            self.assertEqual(tasks.find_concert_posters(), 1)
        find.assert_called_once()
        self.assertEqual(find.call_args.args[0], self.event)


@override_settings(DEGOOG_URL=DEGOOG)
class PosterPicker(PosterTestCase):
    """Find poster and pick views."""

    def setUp(self):
        """Set up test data."""
        super().setUp()
        self.event = imported_event()
        users = get_user_model().objects
        self.user = users.create_user(username="a", password="x")  # noqa: S106
        self.other = users.create_user(username="b", password="x")  # noqa: S106
        Concert.objects.create(
            item=self.event.item, user=self.user, status=Status.COMPLETED.value
        )
        self.client.force_login(self.user)

    def test_candidates_list_artist_and_web_hits(self):
        """The artist picture comes first, then the web hits."""
        url = reverse("concert_poster_candidates", args=[self.event.item_id])
        with (
            patch.object(artwork, "artist_picture", return_value=DEEZER_PIC),
            patch.object(
                artwork,
                "search_candidates",
                return_value=[
                    {
                        "image_url": "https://search.example/api/proxy/image?u=1",
                        "thumbnail": "https://search.example/api/proxy/image?u=t",
                        "title": "BABYMETAL 2023 poster",
                        "page_url": "",
                    }
                ],
            ),
        ):
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertLess(content.index(DEEZER_PIC), content.index("u=1"))
        self.assertContains(resp, "BABYMETAL (artist picture)")

    def test_candidates_require_tracking(self):
        """Users who do not track the concert get a 404."""
        self.client.force_login(self.other)
        url = reverse("concert_poster_candidates", args=[self.event.item_id])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_pick_stores_allowed_url(self):
        """A picked candidate is downloaded and becomes the poster."""
        url = reverse("concert_poster_pick", args=[self.event.item_id])
        with patch.object(posters.requests, "get", return_value=response(jpeg_bytes())):
            self.client.post(url, {"url": DEEZER_PIC})
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, f"{self.event.item_id}.webp")

    def test_pick_rejects_foreign_url(self):
        """Arbitrary URLs are never fetched."""
        url = reverse("concert_poster_pick", args=[self.event.item_id])
        with patch.object(posters.requests, "get") as get:
            self.client.post(url, {"url": "http://127.0.0.1:8000/admin"})
        get.assert_not_called()
        self.event.refresh_from_db()
        self.assertEqual(self.event.poster, "")


class TourTitleMigration(PosterTestCase):
    """Migration 0069 renames setlist.fm concerts after their tour."""

    def test_renames_only_provider_titles(self):
        """Band @ Venue becomes Band - Tour; custom titles stay."""
        migration = importlib.import_module("app.migrations.0069_concert_poster_search")
        event = imported_event()
        event.item.source = Sources.SETLISTFM.value
        event.item.title = "BABYMETAL @ Palladium"
        event.item.save()
        migration.tour_titles(django_apps, None)
        event.item.refresh_from_db()
        self.assertEqual(event.item.title, "BABYMETAL - BABYMETAL WORLD TOUR 2023")
        event.item.title = "My night out"
        event.item.save()
        migration.tour_titles(django_apps, None)
        event.item.refresh_from_db()
        self.assertEqual(event.item.title, "My night out")


class RepairMissingFiles(PosterTestCase):
    """Posters whose file is gone are restored or searched again."""

    def test_eventim_poster_downloaded_again(self):
        """An Eventim poster comes back from its source URL."""
        event = imported_event(poster="999.webp", poster_source_url=EVENTIM_POSTER)
        with patch.object(posters.requests, "get", return_value=response(jpeg_bytes())):
            self.assertEqual(artwork.repair_missing_files(), 1)
        event.refresh_from_db()
        event.item.refresh_from_db()
        self.assertEqual(event.poster, f"{event.item_id}.webp")
        self.assertTrue((self.dir / event.poster).is_file())
        self.assertRegex(event.item.image, r"\?v=\d+$")

    def test_other_poster_goes_back_to_search(self):
        """Without a source URL the event is searched again."""
        event = imported_event(poster="999.webp", poster_searched_at=timezone.now())
        self.assertEqual(artwork.repair_missing_files(), 1)
        event.refresh_from_db()
        self.assertEqual(event.poster, "")
        self.assertIsNone(event.poster_searched_at)
        self.assertEqual(event.item.image, settings.IMG_NONE)
        self.assertEqual(artwork.events_without_poster(5), [event])

    def test_existing_file_untouched(self):
        """Posters on disk are left alone."""
        event = imported_event(poster="5.webp")
        (self.dir / "5.webp").write_bytes(b"x")
        self.assertEqual(artwork.repair_missing_files(), 0)
        event.refresh_from_db()
        self.assertEqual(event.poster, "5.webp")

    def test_command_repairs_and_searches(self):
        """repair_concert_posters restores files and searches until done."""
        imported_event(poster="999.webp")
        out = io.StringIO()
        with patch.object(artwork, "find_poster", return_value=False) as find:
            call_command("repair_concert_posters", stdout=out)
        find.assert_called_once()
        self.assertIn("Missing poster files: 1", out.getvalue())


class HeadlinerMigration(PosterTestCase):
    """Migration 0070 re-picks setlist.fm headliners."""

    def test_tour_act_becomes_headliner(self):
        """The act with a tour headlines; the provider title follows."""
        migration = importlib.import_module("app.migrations.0070_setlistfm_headliners")
        event = imported_event(
            venue_name="Turbinenhalle",
            tour_name="",
            artists=[
                {"name": "Static Dress", "headliner": True},
                {"name": "Paleface Swiss", "headliner": False},
            ],
            setlists={
                "Static Dress": {"tour": "", "sets": [{"songs": [{}] * 14}]},
                "Paleface Swiss": {
                    "tour": "European Tour 2026",
                    "sets": [{"songs": [{}] * 11}],
                },
            },
        )
        event.item.source = Sources.SETLISTFM.value
        event.item.title = "Static Dress @ Turbinenhalle"
        event.item.save()
        migration.fix_headliners(django_apps, None)
        event.refresh_from_db()
        event.item.refresh_from_db()
        self.assertEqual(
            event.artists[0], {"name": "Paleface Swiss", "headliner": True}
        )
        self.assertFalse(event.artists[1]["headliner"])
        self.assertEqual(event.tour_name, "European Tour 2026")
        self.assertEqual(event.item.title, "Paleface Swiss - European Tour 2026")
