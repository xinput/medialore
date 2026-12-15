from django.core.management.base import BaseCommand

from app.item_facts import DEFAULT_BATCH_LIMIT, backfill_batch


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
            if limit is None:
                processed = backfill_batch()
            else:
                processed = backfill_batch(
                    limit=min(DEFAULT_BATCH_LIMIT, limit - total)
                )
            if not processed:
                break
            total += processed
            self.stdout.write(f"Processed {total} items")
        self.stdout.write(f"Backfilled facts for {total} items")
