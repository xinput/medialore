import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from app.discover.netflix import refresh as netflix_refresh
from app.item_facts import backfill_batch
from app.models import UserMessage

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


@shared_task(name="Refresh Netflix top 10")
def refresh_netflix_top10():
    """Refresh the stored Netflix top 10 for regions users have set."""
    return netflix_refresh()


@shared_task(name="Backfill item facts")
def backfill_item_facts():
    """Fill runtime, release year and genres for one batch of tracked items."""
    processed = backfill_batch()
    logger.info("Backfilled facts for %s items.", processed)
    return processed
