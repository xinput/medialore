"""Enumerations and media type groupings shared by all models."""

from django.db import models


class Sources(models.TextChoices):
    """Choices for the source of the item."""

    TMDB = "tmdb", "The Movie Database"
    MAL = "mal", "MyAnimeList"
    MANGAUPDATES = "mangaupdates", "MangaUpdates"
    IGDB = "igdb", "Internet Game Database"
    OPENLIBRARY = "openlibrary", "Open Library"
    HARDCOVER = "hardcover", "Hardcover"
    COMICVINE = "comicvine", "Comic Vine"
    BGG = "bgg", "BoardGameGeek"
    TVDB = "tvdb", "TheTVDB"
    EVENTIM = "eventim", "Eventim"
    SETLISTFM = "setlistfm", "setlist.fm"
    MANUAL = "manual", "Manual"


class MediaTypes(models.TextChoices):
    """Choices for the media type of the item."""

    TV = "tv", "TV Show"
    SEASON = "season", "TV Season"
    EPISODE = "episode", "Episode"
    MOVIE = "movie", "Movie"
    ANIME = "anime", "Anime"
    ANIME_SERIES = "animeseries", "Anime Series"
    ANIME_SEASON = "animeseason", "Anime Season"
    ANIME_EPISODE = "animeepisode", "Anime Episode"
    MANGA = "manga", "Manga"
    GAME = "game", "Game"
    BOOK = "book", "Book"
    COMIC = "comic", "Comic"
    BOARDGAME = "boardgame", "Boardgame"
    CONCERT = "concert", "Concert"


# Media types grouped by their level in the series -> season -> episode
# hierarchy. TV and TVDB-backed anime mirror each other level by level, so
# check membership in these sets rather than comparing against the TV type
# alone - otherwise anime is silently left out.
SERIES_MEDIA_TYPES = frozenset(
    {MediaTypes.TV.value, MediaTypes.ANIME_SERIES.value},
)


SEASON_MEDIA_TYPES = frozenset(
    {MediaTypes.SEASON.value, MediaTypes.ANIME_SEASON.value},
)


EPISODE_MEDIA_TYPES = frozenset(
    {MediaTypes.EPISODE.value, MediaTypes.ANIME_EPISODE.value},
)


# The TVDB-backed anime hierarchy (not the flat MAL-backed ``anime`` type).
ANIME_HIERARCHY_MEDIA_TYPES = frozenset(
    {
        MediaTypes.ANIME_SERIES.value,
        MediaTypes.ANIME_SEASON.value,
        MediaTypes.ANIME_EPISODE.value,
    },
)


# TV/Season/AnimeSeries/AnimeSeason compute end_date/progressed_at as
# read-only @property methods (aggregated from their episodes' real
# end_date), not stored DB columns - an F("end_date") queryset annotation
# would fail on these with "Cannot resolve keyword 'end_date' into field".
MEDIA_TYPES_WITH_COMPUTED_DATES = SERIES_MEDIA_TYPES | SEASON_MEDIA_TYPES


class Status(models.TextChoices):
    """Choices for item status."""

    COMPLETED = "Completed", "Completed"
    IN_PROGRESS = "In progress", "In Progress"
    PLANNING = "Planning", "Planning"
    PAUSED = "Paused", "Paused"
    DROPPED = "Dropped", "Dropped"


class UserMessageLevel(models.TextChoices):
    """Choices for persistent user messages."""

    SUCCESS = "success", "Success"
    WARNING = "warning", "Warning"
    ERROR = "error", "Error"
    INFO = "info", "Info"
