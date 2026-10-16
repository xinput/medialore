import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from app.concerts import artwork as concert_artwork
from app.concerts import refresh as concert_refresh
from app.concerts import sync as concert_sync
from app.models import UserMessage
from app.providers import setlistfm

logger = logging.getLogger(__name__)


@shared_task(name="Cleanup user messages")
def cleanup_user_messages():
    """Delete shown user messages older than the configured retention window."""
    cutoff = timezone.now() - timedelta(days=settings.USER_MESSAGE_RETENTION_DAYS)
    deleted_count, _ = UserMessage.objects.filter(
        shown_at__isnull=False,
        shown_at__lt=cutoff,
    ).delete()

    logger.info("Deleted %s old shown user messages.", deleted_count)

    return deleted_count


@shared_task(name="Sync concert setlists")
def sync_concert_setlists():
    """Fetch setlist.fm setlists for concerts whose check is due."""
    if not setlistfm.enabled():
        return 0
    changed = 0
    for event in concert_sync.due_events(timezone.localdate()):
        try:
            changed += concert_sync.sync_event(event)
        except Exception:  # one bad event must not stop the nightly run
            logger.exception("Setlist sync crashed for %s", event)
    logger.info("Concert setlist sync: %s events changed.", changed)
    return changed


@shared_task(name="Refresh Eventim concerts")
def refresh_eventim_concerts():
    """Look upcoming Eventim concerts up again for date or venue changes."""
    changed = 0
    for event in concert_refresh.events_to_refresh(timezone.localdate()):
        try:
            changed += bool(concert_refresh.refresh_event(event))
        except Exception:  # one bad event must not stop the weekly run
            logger.exception("Eventim refresh crashed for %s", event)
    logger.info("Eventim refresh: %s events changed.", changed)
    return changed


# Each search makes up to two degoog queries and a few downloads.
POSTER_SEARCH_BATCH = 40


@shared_task(name="Find concert posters")
def find_concert_posters():
    """Search posters for concerts that came without one (setlist.fm imports).

    Posters whose file went missing are restored or searched again first.
    """
    try:
        repaired = concert_artwork.repair_missing_files()
    except Exception:  # the search below must run even if the repair fails
        logger.exception("Concert poster repair crashed")
        repaired = 0
    if repaired:
        logger.warning("Concert posters: %s files were missing.", repaired)
    found = 0
    for event in concert_artwork.events_without_poster(POSTER_SEARCH_BATCH):
        try:
            found += concert_artwork.find_poster(event)
        except Exception:  # one bad event must not stop the nightly run
            logger.exception("Poster search crashed for %s", event)
    logger.info("Concert poster search: %s posters stored.", found)
    return found
