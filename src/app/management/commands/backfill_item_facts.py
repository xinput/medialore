from django.core.management.base import BaseCommand

from app.item_facts import backfill_batch

BATCH_SIZE = 50


class Command(BaseCommand):
    """Fill runtime, release year and genres for tracked items."""

    help = "Backfill item facts in batches until none are left"

    def add_arguments(self, parser):
        """Add command arguments."""
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Stop after processing this many items",
        )

    def handle(self, *args, **options):  # noqa: ARG002
        """Run batches until nothing is left or the limit is reached."""
        limit = options["limit"]
        total = 0
        while limit is None or total < limit:
            size = BATCH_SIZE if limit is None else min(BATCH_SIZE, limit - total)
            processed = backfill_batch(limit=size)
            if not processed:
                break
            total += processed
            self.stdout.write(f"Processed {total} items")
        self.stdout.write(f"Backfilled facts for {total} items")
