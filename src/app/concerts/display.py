"""Prepare concert snapshot data for the detail page."""

import datetime

from django.db.models import Q
from django.utils import timezone
from django.utils.timesince import timesince, timeuntil

from app.models import Concert, Status


def _relative(day, today):
    if day == today:
        return "today"
    moment = datetime.datetime.combine(day, datetime.time())
    now = datetime.datetime.combine(today, datetime.time())
    if day > today:
        return f"in {timeuntil(moment, now, depth=1)}"
    return f"{timesince(moment, now, depth=1)} ago"


def _set_label(raw_set):
    if raw_set.get("encore"):
        return f"Encore {raw_set['encore']}"
    return raw_set.get("name") or ""


def _setlist_blocks(concert):
    """Return one block per act with setlist data, lineup order first."""
    setlists = concert.get("setlists") or {}
    names = [a["name"] for a in concert.get("artists") or []]
    names += [name for name in setlists if name not in names]
    blocks = []
    for index, name in enumerate(n for n in names if n in setlists):
        setlist = setlists[name]
        sets = [
            {"label": _set_label(raw_set), "songs": raw_set.get("songs") or []}
            for raw_set in setlist.get("sets") or []
        ]
        blocks.append(
            {
                "artist": name,
                "open": index == 0,
                "url": setlist.get("url") or "",
                "tour": setlist.get("tour") or "",
                "sets": sets,
                "song_count": sum(len(s["songs"]) for s in sets),
            }
        )
    return blocks


def _festival_days(concert):
    """Group festival setlists by day, then stage; acts by song count."""
    days = {}
    for name, setlist in (concert.get("setlists") or {}).items():
        day = days.setdefault(setlist.get("date") or concert["date"], {})
        stage = day.setdefault(
            setlist.get("venue_id") or "",
            {
                "venue_id": setlist.get("venue_id") or "",
                "venue_name": setlist.get("venue_name") or "",
                "blocks": [],
            },
        )
        stage["blocks"].extend(
            _setlist_blocks({"setlists": {name: setlist}, "artists": []})
        )
    grouped = []
    for iso_day in sorted(days):
        stages = sorted(days[iso_day].values(), key=lambda s: s["venue_name"])
        for stage in stages:
            stage["blocks"].sort(key=lambda b: b["song_count"], reverse=True)
            for block in stage["blocks"]:
                block["open"] = False
        grouped.append(
            {
                "date": iso_day,
                "label": datetime.date.fromisoformat(iso_day).strftime("%a, %-d %b %Y"),
                "stages": stages,
            }
        )
    return grouped


def format_date_line(day, end_day=None, time=None):
    """Return "Sat, 14 Nov 2026 · 19:00" (plus the end day for multi-day events)."""
    line = day.strftime("%a, %-d %b %Y")
    if end_day:
        line += f" \u2013 {end_day.strftime('%a, %-d %b %Y')}"
    if time:
        line += f" · {time}"
    return line


def detail_context(metadata):
    """Return the template context for a concert's detail page."""
    concert = metadata["concert"]
    day = datetime.date.fromisoformat(concert["date"])
    last_day = (
        datetime.date.fromisoformat(concert["end_date"])
        if concert.get("end_date")
        else day
    )
    today = timezone.localdate()
    upcoming = last_day >= today

    date_line = format_date_line(
        day, concert.get("end_date") and last_day, concert.get("time")
    )

    lat, lon = concert.get("lat"), concert.get("lon")
    map_url = (
        f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=16/{lat}/{lon}"
        if lat is not None and lon is not None
        else ""
    )
    location = ", ".join(
        part
        for part in (
            concert.get("venue_name"),
            concert.get("city"),
            concert.get("country"),
        )
        if part
    )
    return {
        "date_line": date_line,
        "relative": _relative(day, today),
        "location": location,
        "map_url": map_url,
        "artists": concert.get("artists") or [],
        "tour_name": concert.get("tour_name") or "",
        "info": concert.get("info") or "",
        "upcoming": upcoming,
        "ticket_url": concert.get("ticket_url") if upcoming else "",
        "is_festival": bool(concert.get("is_festival")),
        "festival_days": _festival_days(concert) if concert.get("is_festival") else [],
        "setlists": [] if concert.get("is_festival") else _setlist_blocks(concert),
        "eventim_listed": concert.get("eventim_listed", True),
    }


def details_card(metadata):
    """Return the key facts for the generic details card."""
    concert = metadata["concert"]
    card = {
        "date": concert["date"],
        "end_date": concert.get("end_date"),
        "venue": concert.get("venue_name"),
        "city": concert.get("city"),
        "country": concert.get("country"),
    }
    return {key: value for key, value in card.items() if value}


def concerts_to_confirm(user, limit=5):
    """Return the user's Planning concerts that are over, oldest first."""
    today = timezone.localdate()
    concerts = (
        Concert.objects.filter(
            user=user,
            status=Status.PLANNING.value,
            item__concert_event__isnull=False,
        )
        .select_related("item__concert_event")
        .order_by("item__concert_event__date")
    )
    over = [
        concert
        for concert in concerts
        if (concert.item.concert_event.end_date or concert.item.concert_event.date)
        < today
    ]
    return over[:limit]


def upcoming_concerts(user, limit):
    """Return the user's upcoming Planning concerts, soonest first.

    Shaped like BasicMedia.get_home_status_flat so the home rail can render it.
    """
    today = timezone.localdate()
    concerts = (
        Concert.objects.filter(
            user=user,
            status=Status.PLANNING.value,
            item__concert_event__isnull=False,
        )
        .filter(
            Q(item__concert_event__end_date__gte=today)
            | Q(
                item__concert_event__end_date__isnull=True,
                item__concert_event__date__gte=today,
            )
        )
        .select_related("item__concert_event")
        .order_by("item__concert_event__date", "item__concert_event__time")
    )
    return {"items": list(concerts[:limit]), "total": concerts.count()}
