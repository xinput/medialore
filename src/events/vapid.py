"""VAPID key pair and subject for Web Push.

Keys come from VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY when both are set.
Otherwise a pair is generated once and stored in the database, the same
way Tunelore does it, so push works without any manual setup.
"""

import base64
from urllib.parse import urlparse

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from py_vapid import Vapid01

from events.models import VapidKeys

STORED_KEYS_PK = 1


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def generate_vapid_keys():
    """Return a new (public, private) key pair, base64url-encoded."""
    key = Vapid01()
    key.generate_keys()

    private_value = key.private_key.private_numbers().private_value
    private_b64 = _b64url(private_value.to_bytes(32, "big"))
    public_b64 = _b64url(
        key.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint),
    )
    return public_b64, private_b64


def get_vapid_keys():
    """Return the (public, private) key pair, creating a stored one if needed."""
    if settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY:
        return settings.VAPID_PUBLIC_KEY, settings.VAPID_PRIVATE_KEY

    stored = VapidKeys.objects.filter(pk=STORED_KEYS_PK).first()
    if stored is None:
        public_key, private_key = generate_vapid_keys()
        # get_or_create keeps one pair when two workers start at once
        stored, _ = VapidKeys.objects.get_or_create(
            pk=STORED_KEYS_PK,
            defaults={"public_key": public_key, "private_key": private_key},
        )
    return stored.public_key, stored.private_key


def get_vapid_subject():
    """Return the JWT subject push services require.

    An explicit VAPID_SUBJECT wins. Otherwise use the app's https origin,
    then a mailto: fallback.
    """
    if settings.VAPID_SUBJECT:
        return settings.VAPID_SUBJECT

    base_url = getattr(settings, "BASE_URL", None) or ""
    parsed = urlparse(base_url)
    if parsed.scheme == "https" and parsed.netloc:
        return f"https://{parsed.netloc}"
    return "mailto:medialore@localhost"
