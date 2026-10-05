from django.core.management.base import BaseCommand

from events.vapid import generate_vapid_keys


class Command(BaseCommand):
    """Generate a VAPID key pair for Web Push notifications."""

    help = "Generate a VAPID key pair and print the env var values to set."

    def handle(self, *args, **options):  # noqa: ARG002
        """Generate and print the key pair."""
        public_b64, private_b64 = generate_vapid_keys()

        self.stdout.write(self.style.SUCCESS("Add these to your .env file:"))
        self.stdout.write(f"VAPID_PRIVATE_KEY={private_b64}")
        self.stdout.write(f"VAPID_PUBLIC_KEY={public_b64}")
