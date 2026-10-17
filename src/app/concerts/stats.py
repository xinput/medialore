"""Statistics over the concerts a user attended."""

import datetime
from collections import Counter

from django.utils import timezone

from app.concerts.text import venue_key
from app.models import Concert, Status

TOP_N = 10
DATED_KEY_SEPARATOR = " · "


def _as_date(value):
    if isinstance(value, datetime.datetime):
        return timezone.localdate(value) if timezone.is_aware(value) else value.date()
    return value


def _top(counter):
    """Return the TOP_N entries, most first, ties by name."""
    ranked = sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"name": name, "count": count} for name, count in ranked[:TOP_N]]


def _venue_counts(events):
    """Count concerts per venue, merging spellings like "E-Werk" and "E-Werk Köln".

    Each venue is shown by its shortest spelling; venues of the same name in
    different cities get the city added: "E-Werk (Erlangen)".
    """
    counts, labels = Counter(), {}
    for event in events:
        if not event.venue_name:
            continue
        key = venue_key(event.venue_name, event.city)
        counts[key] += 1
        name = event.venue_name
        if key not in labels or (len(name), name) < (
            len(labels[key][0]),
            labels[key][0],
        ):
            labels[key] = (name, event.city)
    shared = Counter(name for name, _ in labels.values())
    venues = Counter()
    for key, count in counts.items():
        name, city = labels[key]
        venues[f"{name} ({city})" if shared[name] > 1 and city else name] += count
    return venues


def _acts(event):
    """Return the acts of a concert, each once."""
    if event.setlists:
        names = {key.split(DATED_KEY_SEPARATOR)[0] for key in event.setlists}
    else:
        names = {artist["name"] for artist in event.artists}
    return sorted(names)


def _count_songs(event, songs):
    """Add the songs heard at a concert (no tapes, no empty names)."""
    for key, setlist in event.setlists.items():
        act = key.split(DATED_KEY_SEPARATOR)[0]
        for raw_set in setlist.get("sets") or []:
            for song in raw_set.get("songs") or []:
                if song.get("name") and not song.get("tape"):
                    songs[(song["name"], act)] += 1


def concert_stats(user, start_date, end_date):
    """Return concert figures for the date range, or None without concerts."""
    concerts = Concert.objects.filter(
        user=user,
        status=Status.COMPLETED.value,
        item__concert_event__isnull=False,
    ).select_related("item__concert_event")
    start, end = _as_date(start_date), _as_date(end_date)
    if start:
        concerts = concerts.filter(item__concert_event__date__gte=start)
    if end:
        concerts = concerts.filter(item__concert_event__date__lte=end)
    events = [concert.item.concert_event for concert in concerts]
    if not events:
        return None

    years, artists, cities, songs = (Counter() for _ in range(4))
    for event in events:
        years[event.date.year] += 1
        artists.update(_acts(event))
        if event.city:
            cities[event.city] += 1
        _count_songs(event, songs)

    ranked_songs = sorted(songs.items(), key=lambda pair: (-pair[1], pair[0]))
    return _with_display(
        {
            "count": len(events),
            "per_year": [
                {"year": year, "count": years[year]} for year in sorted(years)
            ],
            "top_artists": _top(artists),
            "top_venues": _top(_venue_counts(events)),
            "top_cities": _top(cities),
            "top_songs": [
                {"song": name, "artist": act, "count": count}
                for (name, act), count in ranked_songs[:TOP_N]
            ],
            "songs_total": sum(songs.values()),
        }
    )


def _with_display(stats):
    """Add the values the statistics template renders."""
    stats["max_per_year"] = max(row["count"] for row in stats["per_year"])
    lists = [
        ("Top artists", stats["top_artists"]),
        ("Top venues", stats["top_venues"]),
        ("Top cities", stats["top_cities"]),
    ]
    stats["lists"] = [
        {
            "title": title,
            "entries": [{"label": e["name"], "count": e["count"]} for e in entries],
        }
        for title, entries in lists
    ]
    stats["lists"].append(
        {
            "title": "Most heard songs",
            "entries": [
                {"label": f"{s['song']} · {s['artist']}", "count": s["count"]}
                for s in stats["top_songs"]
            ],
        }
    )
    return stats
