"""Pick setlist.fm headliners again with the tour-based rule.

Self-contained copy of app.providers.setlistfm.headliner_rank, so the
migration keeps working when that code changes.
"""

import unicodedata

from django.db import migrations


def _norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(text.replace("&", " and ").split())


def _rank(name, setlist):
    tour = (setlist or {}).get("tour") or ""
    songs = sum(len(s.get("songs") or []) for s in (setlist or {}).get("sets") or [])
    named = bool(tour) and f" {_norm(name)} " in f" {_norm(tour)} "
    return (named, bool(tour), songs)


def _title(artist, tour, venue):
    return f"{artist} - {tour}" if tour else f"{artist} @ {venue}"


def fix_headliners(apps, schema_editor):  # noqa: ARG001
    """Re-pick the headliner of tracked setlist.fm concerts (not festivals)."""
    concert_event = apps.get_model("app", "ConcertEvent")
    events = concert_event.objects.select_related("item").filter(
        item__source="setlistfm", is_festival=False
    )
    for event in events:
        artists = list(event.artists or [])
        if len(artists) < 2:  # noqa: PLR2004
            continue
        old = next((a for a in artists if a.get("headliner")), artists[0])
        # Current headliner first, so ties keep it
        candidates = [old] + [a for a in artists if a is not old]
        new = max(candidates, key=lambda a: _rank(a["name"], event.setlists.get(a["name"])))
        if new is old:
            continue
        old_title = _title(old["name"], event.tour_name, event.venue_name)
        new_tour = (event.setlists.get(new["name"]) or {}).get("tour") or ""
        event.artists = [{**new, "headliner": True}] + [
            {**a, "headliner": False} for a in artists if a is not new
        ]
        event.tour_name = new_tour
        event.save(update_fields=["artists", "tour_name"])
        # Only titles the provider made; never a title the user changed
        if event.item.title == old_title:
            event.item.title = _title(new["name"], new_tour, event.venue_name)
            event.item.save(update_fields=["title"])


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0069_concert_poster_search"),
    ]

    operations = [
        migrations.RunPython(fix_headliners, migrations.RunPython.noop),
    ]
