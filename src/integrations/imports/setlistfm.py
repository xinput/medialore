"""Import the concerts a user marked as attended on setlist.fm."""

import logging

from app.concerts import snapshot
from app.concerts.text import norm_name
from app.metadata_sync import upsert_item
from app.models import Concert, ConcertEvent, MediaTypes, Sources, Status
from app.providers import setlistfm
from integrations.imports.helpers import backdate_media_instance

logger = logging.getLogger(__name__)
MAX_PAGES = 100  # 2000 attended setlists


def importer(username, user, mode):
    """Import attended concerts; return (counts, warnings) like other importers."""
    return SetlistfmImporter(username, user, mode).import_data()


def _city_key(city):
    return norm_name((city or "").split("/")[0])


class SetlistfmImporter:
    """Turn a user's attended setlists into Completed concerts."""

    def __init__(self, username, user, mode):
        """Store the import settings."""
        self.username = username
        self.user = user
        self.mode = mode
        self.warnings = []
        self.imported = 0

    def _fetch(self):
        raws = []
        for page in range(1, MAX_PAGES + 1):
            response = setlistfm.attended(self.username, page)
            if not response:
                if page == 1:
                    self.warnings.append(f"setlist.fm user {self.username} not found")
                break
            raws.extend(response.get("setlist") or [])
            per_page = response.get("itemsPerPage") or setlistfm.RESULTS_PER_PAGE
            if page * per_page >= (response.get("total") or 0):
                break
        return raws

    @staticmethod
    def _groups(raws):
        """Group setlists into events; festival stages share city and date."""
        groups = {}
        for raw in raws:
            venue = raw.get("venue") or {}
            if setlistfm.is_stage_name(venue.get("name")):
                key = (
                    "city",
                    _city_key((venue.get("city") or {}).get("name")),
                    raw["eventDate"],
                )
            else:
                key = ("venue", venue.get("id"), raw["eventDate"])
            groups.setdefault(key, []).append(raw)
        return groups

    def _tracked_elsewhere(self):
        events = ConcertEvent.objects.filter(item__concert__user=self.user)
        return {
            (event.date.isoformat(), _city_key(event.city)): event.item_id
            for event in events
        }

    def import_data(self):
        """Run the import."""
        tracked = self._tracked_elsewhere()
        for key, raws in self._groups(self._fetch()).items():
            metadata = setlistfm.metadata_from_setlists(raws)
            metadata["concert"]["is_festival"] = key[0] == "city"
            self._import_event(metadata, tracked)
        warnings = "\n".join(dict.fromkeys(self.warnings))
        return {MediaTypes.CONCERT.value: self.imported}, warnings

    def _import_event(self, metadata, tracked):
        concert_data = metadata["concert"]
        existing = Concert.objects.filter(
            user=self.user,
            item__media_id=metadata["media_id"],
            item__source=Sources.SETLISTFM.value,
            item__media_type=MediaTypes.CONCERT.value,
        ).first()
        if existing is not None:
            if self.mode == "overwrite":
                event = existing.item.concert_event
                event.setlists = concert_data["setlists"]
                event.save(update_fields=["setlists"])
            return

        other = tracked.get((concert_data["date"], _city_key(concert_data["city"])))
        if other is not None:
            self.warnings.append(
                f"{metadata['title']} on {concert_data['date']}: already tracked"
            )
            return

        item = upsert_item(
            metadata,
            media_id=metadata["media_id"],
            source=Sources.SETLISTFM.value,
            media_type=MediaTypes.CONCERT.value,
        )
        event = snapshot.save_snapshot(item, metadata, sync_festival=False)
        attended_at = event.starts_at()
        concert = Concert(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=attended_at,
        )
        backdate_media_instance(concert, MediaTypes.CONCERT.value, attended_at)
        concert.save()
        tracked[(concert_data["date"], _city_key(concert_data["city"]))] = item.pk
        self.imported += 1
