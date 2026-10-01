"""Helpers shared by the TV and anime episode webhook handlers."""

# Media servers sometimes send the same "played" webhook several times
# within a few seconds (#689); plays closer together than this are one play.
DUPLICATE_PLAY_SECONDS = 5


def seconds_since_duplicate_play(episode_model, episode_item, season, now):
    """Return the seconds since the latest play if ``now`` duplicates it.

    Returns None when there is no play of this episode within
    DUPLICATE_PLAY_SECONDS of ``now``, so a new play should be recorded.
    """
    latest_episode = (
        episode_model.objects.filter(
            item=episode_item,
            related_season=season,
        )
        .order_by("-end_date")
        .first()
    )
    if latest_episode is None or not latest_episode.end_date:
        return None

    time_diff = abs((now - latest_episode.end_date).total_seconds())
    return time_diff if time_diff < DUPLICATE_PLAY_SECONDS else None
