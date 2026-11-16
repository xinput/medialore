"""Duplicate-play detection shared by the webhook handlers."""

from django.core.cache import cache

# Media servers sometimes send the same "played" webhook several times
# within a few seconds (#689), e.g. Jellyfin's MarkPlayed followed by Stop;
# plays closer together than this are one play.
DUPLICATE_PLAY_SECONDS = 5


def claim_play(user, item):
    """Return True if this play should be recorded, False if it is a repeat.

    The first "played" webhook for a user and item claims a short-lived
    cache key; repeats inside DUPLICATE_PLAY_SECONDS find it taken. The
    stored end_date is cut to the minute, so it cannot tell plays a few
    seconds apart across a minute boundary from a real rewatch. cache.add
    is atomic, so two webhooks arriving at once also count as one play.
    """
    key = f"webhook_play:{user.id}:{item.id}"
    return cache.add(key, value=True, timeout=DUPLICATE_PLAY_SECONDS)
