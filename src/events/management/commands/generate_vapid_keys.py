import base64

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.core.management.base import BaseCommand
from py_vapid import Vapid01


class Command(BaseCommand):
    """Generate a VAPID key pair for Web Push notifications."""

    help = "Generate a VAPID key pair and print the env var values to set."

    def handle(self, *args, **options):  # noqa: ARG002
        """Generate and print the key pair."""
        vapid = Vapid01()
        vapid.generate_keys()

        private_value = vapid.private_key.private_numbers().private_value
        private_b64 = (
            base64.urlsafe_b64encode(private_value.to_bytes(32, "big"))
            .rstrip(b"=")
            .decode()
        )

        public_bytes = vapid.public_key.public_bytes(
            Encoding.X962,
            PublicFormat.UncompressedPoint,
        )
        public_b64 = base64.urlsafe_b64encode(public_bytes).rstrip(b"=").decode()

        self.stdout.write(self.style.SUCCESS("Add these to your .env file:"))
        self.stdout.write(f"VAPID_PRIVATE_KEY={private_b64}")
        self.stdout.write(f"VAPID_PUBLIC_KEY={public_b64}")
