"""Tests for the setlist.fm provider."""

import json
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from app.providers import services, setlistfm

mock_path = Path(__file__).resolve().parent.parent / "mock_data"
RAMMSTEIN_MBID = "b2d122f9-eadb-4930-a196-8f221eeb0c66"


def fixture(name):
    """Load a setlist.fm fixture."""
    return json.loads((mock_path / f"setlistfm_{name}.json").read_text())


def fake_api(provider, method, url, *, params=None, **kwargs):  # noqa: ARG001
    """Answer setlist.fm calls from the recorded fixtures."""
    if url.endswith("/search/artists"):
        return fixture("artists_rammstein")
    if params and params.get("venueId"):
        return fixture("event_gelsenkirchen")
    return fixture("setlists_rammstein")


@override_settings(SETLISTFM_API="test-key")
class SetlistfmProvider(TestCase):
    """setlist.fm provider tests."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        patcher = patch.object(services, "api_request", side_effect=fake_api)
        self.api = patcher.start()
        self.addCleanup(patcher.stop)

    def test_resolve_artist_prefers_exact(self):
        """Exact name wins over members clubs and tribute bands."""
        artist = setlistfm.resolve_artist("rammstein")
        self.assertEqual(artist["mbid"], RAMMSTEIN_MBID)
        self.assertEqual(artist["name"], "Rammstein")

    def test_search_uses_mbid(self):
        """Setlists are searched by mbid, not by the fuzzy name."""
        setlistfm.search("Rammstein", 1)
        setlist_call = self.api.call_args_list[-1]
        self.assertEqual(setlist_call.kwargs["params"]["artistMbid"], RAMMSTEIN_MBID)
        self.assertNotIn("artistName", setlist_call.kwargs["params"])

    def test_search_passes_filters(self):
        """Year and city go to setlist.fm."""
        setlistfm.search("Rammstein", 2, year=2024, city="Gelsenkirchen")
        params = self.api.call_args_list[-1].kwargs["params"]
        self.assertEqual(params["year"], 2024)
        self.assertEqual(params["cityName"], "Gelsenkirchen")
        self.assertEqual(params["p"], 2)

    def test_search_groups_by_venue_and_date(self):
        """One result per venue and date."""
        results = setlistfm.search("Rammstein", 1)["results"]
        ids = [r["media_id"] for r in results]
        self.assertEqual(len(ids), len(set(ids)))
        for media_id in ids:
            self.assertRegex(media_id, r"^[0-9a-f]{7,8}_\d{4}-\d{2}-\d{2}$")
        self.assertIn("4bd78fbe_2024-07-31", ids)
        first = results[0]
        self.assertEqual(first["title"], "Rammstein - Stadium Tour")
        self.assertEqual(first["date"], "2024-07-31")
        self.assertEqual(first["city"], "Gelsenkirchen")
        self.assertEqual(first["source"], "setlistfm")

    def test_search_area_reads_more_pages_and_filters(self):
        """With an area, several pages are read and far shows are hidden."""
        gelsenkirchen = (51.5547, 7.0678, 50)
        data = setlistfm.search("Rammstein", 1, area=gelsenkirchen)
        self.assertTrue(data["results"])
        self.assertEqual({r["city"] for r in data["results"]}, {"Gelsenkirchen"})
        self.assertGreater(data["hidden"], 0)
        pages = [
            c.kwargs["params"]["p"]
            for c in self.api.call_args_list
            if "artistMbid" in c.kwargs["params"]
        ]
        self.assertGreater(len(pages), 1)

    def test_headliner_is_the_act_with_a_tour(self):
        """A longer support setlist without a tour does not headline."""
        bill = fixture("event_gelsenkirchen")["setlist"]
        headliner, support = bill[0], dict(bill[1])
        support["sets"] = {"set": [{"song": [{"name": f"S{i}"} for i in range(40)]}]}
        support["tour"] = None
        data = setlistfm.metadata_from_setlists([support, headliner])
        self.assertEqual(data["title"], "Rammstein - Stadium Tour")
        self.assertEqual(data["concert"]["artists"][0]["name"], "Rammstein")
        self.assertTrue(data["concert"]["artists"][0]["headliner"])

    def test_headliner_rank(self):
        """Named in the tour beats having a tour beats song count."""
        rank = setlistfm.headliner_rank
        self.assertGreater(
            rank("Paleface Swiss", "Paleface Swiss Europe 2026", 12),
            rank("Static Dress", "Europe 2026", 20),
        )
        self.assertGreater(rank("Paleface Swiss", "Cursed Tour", 12), rank("X", "", 20))
        self.assertGreater(rank("A", "", 20), rank("B", "", 10))

    def test_event_full_bill(self):
        """Venue and date give every act of the show."""
        data = setlistfm.event("4bd78fbe_2024-07-31")
        concert = data["concert"]
        self.assertEqual(data["title"], "Rammstein - Stadium Tour")
        self.assertEqual(
            [a["name"] for a in concert["artists"]], ["Rammstein", "ABÉLARD"]
        )
        self.assertTrue(concert["artists"][0]["headliner"])
        self.assertFalse(concert["artists"][1]["headliner"])
        self.assertEqual(concert["country"], "DE")
        self.assertEqual(concert["setlistfm_venue_id"], "4bd78fbe")
        self.assertIn("Final show", concert["info"])
        self.assertEqual(concert["tour_name"], "Stadium Tour")
        self.assertIsNotNone(concert["lat"])

    def test_event_setlist_details(self):
        """Sets, encores, covers, guests and tapes are parsed."""
        setlist = setlistfm.event("4bd78fbe_2024-07-31")["concert"]["setlists"][
            "Rammstein"
        ]
        self.assertEqual([s["encore"] for s in setlist["sets"]], [0, 1, 2])
        songs = [song for s in setlist["sets"] for song in s["songs"]]
        by_name = {song["name"]: song for song in songs}
        self.assertEqual(by_name["Engel"]["with"], "ABÉLARD")
        fireworks = by_name["Music for the Royal Fireworks"]
        self.assertTrue(fireworks["tape"])
        self.assertEqual(fireworks["cover"], "George Frideric Handel")
        self.assertEqual(setlist["venue_id"], "4bd78fbe")
        self.assertEqual(setlist["date"], "2024-07-31")
        self.assertTrue(setlist["url"].startswith("https://www.setlist.fm/"))

    def test_concert_title(self):
        """The tour names the concert; the venue is the fallback."""
        self.assertEqual(
            setlistfm.concert_title("Architects", "The Classic Symptoms Tour", "X"),
            "Architects - The Classic Symptoms Tour",
        )
        self.assertEqual(
            setlistfm.concert_title("Architects", "", "Palladium"),
            "Architects @ Palladium",
        )

    def test_date_conversion(self):
        """setlist.fm dd-MM-yyyy becomes ISO, and back for the request."""
        data = setlistfm.event("4bd78fbe_2024-07-31")
        self.assertEqual(data["concert"]["date"], "2024-07-31")
        params = self.api.call_args_list[-1].kwargs["params"]
        self.assertEqual(params["date"], "31-07-2024")


@override_settings(SETLISTFM_API="")
class SetlistfmDisabled(TestCase):
    """setlist.fm without an API key."""

    def test_disabled_without_key(self):
        """No key: a provider error, no request."""
        with patch.object(services, "api_request") as api:
            with self.assertRaises(services.ProviderAPIError):
                setlistfm.search("Rammstein", 1)
            api.assert_not_called()
        self.assertFalse(setlistfm.enabled())


def raw_setlist(city, venue_id="aaaa1111", venue="Arena", artist="Rammstein"):
    """Build a minimal raw setlist.fm setlist."""
    return {
        "id": f"id-{venue_id}",
        "eventDate": "31-07-2024",
        "lastUpdated": "2024-08-01T10:00:00.000+0000",
        "artist": {"mbid": RAMMSTEIN_MBID, "name": artist},
        "venue": {
            "id": venue_id,
            "name": venue,
            "city": {"name": city, "country": {"code": "DE"}, "coords": {}},
        },
        "sets": {"set": []},
    }


@override_settings(SETLISTFM_API="test-key")
class SetlistfmLookups(TestCase):
    """find_event, festival_day and is_stage_name."""

    def setUp(self):
        """Set up test data."""
        cache.clear()
        self.setlists = []
        patcher = patch.object(services, "api_request", side_effect=self.fake)
        self.api = patcher.start()
        self.addCleanup(patcher.stop)

    def fake(self, provider, method, url, *, params=None, **kwargs):  # noqa: ARG002
        """Answer artist search from the fixture, setlists from self.setlists."""
        if url.endswith("/search/artists"):
            return fixture("artists_rammstein")
        if params.get("cityName"):
            return fixture(f"festival_day_p{params['p']}")
        return {"setlist": self.setlists, "total": len(self.setlists)}

    def test_is_stage_name(self):
        """Stage-like venue names only, on word boundaries."""
        for name in ("Utopia Stage", "Zelt Bühne", "Mandora Stage", "Big Tent"):
            self.assertTrue(setlistfm.is_stage_name(name), name)
        for name in ("Veltins-Arena", "Stagecoach Arena", ""):
            self.assertFalse(setlistfm.is_stage_name(name), name)

    def test_find_event_city_match(self):
        """The setlist in the requested city wins."""
        self.setlists = [raw_setlist("Hamburg", "h1"), raw_setlist("Berlin", "b1")]
        found = setlistfm.find_event("Rammstein", "2024-07-31", "berlin")
        self.assertEqual([s["venue"]["id"] for s in found], ["b1"])
        params = self.api.call_args_list[-1].kwargs["params"]
        self.assertEqual(params["artistMbid"], RAMMSTEIN_MBID)
        self.assertEqual(params["date"], "31-07-2024")
        self.assertNotIn("artistName", params)

    def test_find_event_city_suffix(self):
        """'Nürburg/Eifel' matches 'Nürburg'."""
        self.setlists = [raw_setlist("Hamburg", "h1"), raw_setlist("Nürburg", "n1")]
        found = setlistfm.find_event("Rammstein", "2024-07-31", "Nürburg/Eifel")
        self.assertEqual([s["venue"]["id"] for s in found], ["n1"])

    def test_find_event_single_fallback(self):
        """One show that day is taken even if the city differs."""
        self.setlists = [raw_setlist("Gelsenkirchen")]
        found = setlistfm.find_event("Rammstein", "2024-07-31", "Oberhausen")
        self.assertEqual(len(found), 1)

    def test_find_event_ambiguous(self):
        """Several shows, no city match: nothing."""
        self.setlists = [raw_setlist("Hamburg", "h1"), raw_setlist("Köln", "k1")]
        self.assertEqual(setlistfm.find_event("Rammstein", "2024-07-31", "Berlin"), [])

    def test_festival_day_pages(self):
        """All pages of a city and date are read."""
        found = setlistfm.festival_day("Nürburg", "2024-06-08")
        self.assertEqual(len(found), 23)
        pages = [c.kwargs["params"]["p"] for c in self.api.call_args_list]
        self.assertEqual(pages, [1, 2])
        self.assertEqual(
            self.api.call_args_list[0].kwargs["params"]["date"], "08-06-2024"
        )
