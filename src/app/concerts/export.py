"""Export a user's concerts as a zip that Tunelore imports.

Concert tracking moves to Tunelore; this export carries everything the
user owns there: entries (repeats included), the event snapshot with its
setlists and hidden stages, and the stored poster file.
"""

import datetime as dt
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from app.models import Concert, ConcertEvent

FORMAT = "medialore-concerts"
VERSION = 1

# Event fields that are not snapshot data: the item is exported on its own,
# the poster as a file in the zip.
_EXCLUDED_EVENT_FIELDS = {"item", "poster"}


def _plain(value):
    """Return a JSON-serialisable form of a model field value."""
    if isinstance(value, dt.date | dt.time):
        return value.isoformat()
    return value


def _event_data(event):
    """Return every snapshot field of the event."""
    return {
        field.name: _plain(getattr(event, field.name))
        for field in ConcertEvent._meta.concrete_fields
        if field.name not in _EXCLUDED_EVENT_FIELDS
    }


def _entry_data(entry):
    """Return the user's own data of one concert entry."""
    return {
        "status": entry.status,
        "score": float(entry.score) if entry.score is not None else None,
        "notes": entry.notes,
        "start_date": _plain(entry.start_date),
        "end_date": _plain(entry.end_date),
        "created_at": _plain(entry.created_at),
    }


def _poster_path(event):
    """Return the stored poster file, or None when it is not on disk."""
    if not event.poster:
        return None
    path = Path(settings.CONCERT_POSTER_DIR) / event.poster
    return path if path.is_file() else None


def _collect(user):
    """Return the concerts to export, the poster files and the summary."""
    entries = (
        Concert.objects.filter(user=user)
        .select_related("item")
        .order_by("item_id", "created_at")
    )
    by_item = {}
    for entry in entries:
        by_item.setdefault(entry.item, []).append(entry)

    events = ConcertEvent.objects.in_bulk([item.pk for item in by_item])
    concerts = []
    posters = {}
    statuses = Counter()
    summary = {"concerts": 0, "posters": 0, "posters_missing": 0, "skipped": 0}

    for item, item_entries in by_item.items():
        event = events.get(item.pk)
        if event is None:
            summary["skipped"] += 1
            continue
        poster = _poster_path(event)
        name = None
        if poster is not None:
            name = f"posters/{event.poster}"
            posters[name] = poster
            summary["posters"] += 1
        elif event.poster:
            summary["posters_missing"] += 1
        statuses.update(entry.status for entry in item_entries)
        concerts.append(
            {
                "item": {
                    "media_id": item.media_id,
                    "source": item.source,
                    "title": item.title,
                },
                "entries": [_entry_data(entry) for entry in item_entries],
                "event": _event_data(event),
                "poster": name,
            },
        )

    summary["concerts"] = len(concerts)
    summary["entries"] = dict(statuses)
    return concerts, posters, summary


def export_summary(user):
    """Return the counts the export page shows and the export contains."""
    return _collect(user)[2]


def build_export(user):
    """Return the zip bytes of the user's concerts and its summary."""
    concerts, posters, summary = _collect(user)
    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "exportedAt": timezone.now().isoformat(),
        "medialoreVersion": settings.VERSION,
        "concerts": concerts,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        # WebP is already compressed
        for name, path in posters.items():
            z.write(path, name, compress_type=zipfile.ZIP_STORED)
    return buffer.getvalue(), summary
