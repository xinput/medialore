from django.conf import settings
from django.core.management.base import BaseCommand

from events.models import VapidKeys
from events.vapid import get_vapid_keys


class Command(BaseCommand):
    """Create the Web Push key pair on container start if none exists."""

    help = "Create and store a VAPID key pair unless one is configured."

    def handle(self, *args, **options):  # noqa: ARG002
        """Create the stored key pair if needed and report where keys come from."""
        if settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY:
            self.stdout.write("VAPID keys: using VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY")
            return

        existed = VapidKeys.objects.exists()
        get_vapid_keys()
        if existed:
            self.stdout.write("VAPID keys: using the stored key pair")
        else:
            message = "VAPID keys: generated a new key pair"
            self.stdout.write(self.style.SUCCESS(message))
