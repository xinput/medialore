import logging

from app.models import ConcertEvent
from events.models import Event

logger = logging.getLogger(__name__)


def process_concert(item, events_bulk):
    """Add the concert's start from its snapshot; no provider call needed."""
    try:
        concert_event = item.concert_event
    except ConcertEvent.DoesNotExist:
        logger.warning("Concert %s has no event snapshot", item)
        return
    events_bulk.append(
        Event(item=item, content_number=None, datetime=concert_event.starts_at())
    )
