import json
import logging
from collections import defaultdict

import requests
from django.conf import settings
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django_celery_beat.models import PeriodicTask

import app
from app import helpers as app_helpers
from app.models import SEASON_MEDIA_TYPES, MediaTypes, Sources, Status
from app.providers import anime_mappings, services
from app.providers import tvdb as tvdb_provider
from integrations.imports import helpers
from integrations.imports.helpers import MediaImportError, MediaImportUnexpectedError

logger = logging.getLogger(__name__)

TRAKT_API_BASE_URL = "https://api.trakt.tv"
BULK_PAGE_SIZE = 1000

# Per the approved design (Decision 4), ratings/comments reconciliation may
# only ever overwrite these fields on an already-persisted media row -
# status, progress, and other incidental fields (e.g. related_tv) must be
# left untouched on existing rows.
RECONCILE_OVERWRITE_FIELDS = frozenset({"score", "notes"})


def handle_oauth_callback(request, redirect_uri=None):
    """View for getting the Trakt OAuth2 token."""
    code = request.GET["code"]

    url = "https://api.trakt.tv/oauth/token"
    redirect_uri = redirect_uri or app_helpers.build_absolute_app_url(
        request,
        reverse("import_trakt_private"),
    )

    params = {
        "client_id": settings.TRAKT_API,
        "client_secret": settings.TRAKT_API_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }

    try:
        token_response = app.providers.services.api_request(
            "TRAKT",
            "POST",
            url,
            params=params,
        )
    except services.ProviderAPIError as error:
        if error.status_code == requests.codes.unauthorized:
            msg = "Invalid Trakt secret key."
            raise MediaImportError(msg) from error
        raise

    return {
        "refresh_token": token_response["refresh_token"],
        "username": get_username_from_oauth(token_response["access_token"]),
    }


def get_username_from_oauth(access_token):
    """View for getting the Trakt OAuth2 username."""
    url = "https://api.trakt.tv/users/me"

    headers = {
        "Content-Type": "application/json",
        "trakt-api-version": "2",
        "trakt-api-key": settings.TRAKT_API,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        request = app.providers.services.api_request(
            "TRAKT",
            "GET",
            url,
            headers=headers,
        )
    except services.ProviderAPIError as error:
        if error.status_code == requests.codes.unauthorized:
            msg = "Invalid Trakt secret key."
            raise MediaImportError(msg) from error
        raise

    return request["username"]


def get_access_token(encrypted_refresh_token, redirect_uri=None):
    """Get access token from encrypted refresh token."""
    url = "https://api.trakt.tv/oauth/token"

    decrypted_token = helpers.decrypt(encrypted_refresh_token)
    redirect_uri = redirect_uri or app_helpers.build_absolute_app_url(
        None,
        reverse("import_trakt_private"),
    )

    params = {
        "client_id": settings.TRAKT_API,
        "client_secret": settings.TRAKT_API_SECRET,
        "refresh_token": decrypted_token,
        "grant_type": "refresh_token",
    }
    if redirect_uri:
        params["redirect_uri"] = redirect_uri

    try:
        request = app.providers.services.api_request(
            "TRAKT",
            "POST",
            url,
            params=params,
        )
    except services.ProviderAPIError as error:
        if error.status_code == requests.codes.unauthorized:
            msg = "Invalid Trakt secret key."
            raise MediaImportError(msg) from error
        raise

    # refresh tokens are one time use only
    update_refresh_token(encrypted_refresh_token, request["refresh_token"])
    return request["access_token"]


def update_refresh_token(old_token, new_token):
    """Update the refresh token in periodic tasks."""
    periodic_task = PeriodicTask.objects.filter(
        task="Import from Trakt",
        kwargs__contains=f'"token": "{old_token}"',
    ).first()

    if periodic_task:
        task_kwargs = json.loads(periodic_task.kwargs)
        task_kwargs["token"] = helpers.encrypt(new_token)
        periodic_task.kwargs = json.dumps(task_kwargs)
        periodic_task.save()


def importer(token, user, mode, username, redirect_uri=None):
    """Import the user's data from Trakt.

    Can import using either OAuth (token provided) or public username.
    When using OAuth, username should be the authenticated user's username.
    When using public import, username is the Trakt username and token should be None.

    Args:
        token (str, optional): Encrypted OAuth2 refresh token if using OAuth else None
        user: Django user object to import data for
        mode (str): Import mode ("new" or "overwrite")
        username (str): Trakt username to import from
    """
    trakt_importer = TraktImporter(
        username,
        user,
        mode,
        refresh_token=token,
        redirect_uri=redirect_uri,
    )
    return trakt_importer.import_data()


class TraktImporter:
    """Class to handle importing user data from Trakt."""

    def __init__(self, username, user, mode, refresh_token=None, redirect_uri=None):
        """Initialize the importer with user details and mode.

        Args:
            username (str): Trakt username to import from
            user: Django user object to import data for
            mode (str): Import mode ("new" or "overwrite")
            refresh_token (str, optional): Encrypted OAuth2 refresh token if
                using OAuth, None for public import
        """
        self.username = username
        self.user = user
        self.mode = mode
        self.refresh_token = refresh_token
        self.redirect_uri = redirect_uri
        self.user_base_url = f"{TRAKT_API_BASE_URL}/users/{username}"
        self.warnings = []

        # Track existing media to handle "new" mode correctly
        self.existing_media = helpers.get_existing_media(user)
        self._load_existing_watch_instances()

        # AniBridge TVDB<->MAL mapping data, used to detect anime shows/seasons
        # so they're routed to the TVDB-backed Anime models instead of TV -
        # fetched lazily (see mapping_data property) so imports with no
        # anime content never pay for it.
        self._mapping_data = None

        # Track media IDs to delete in overwrite mode
        self.to_delete = defaultdict(lambda: defaultdict(set))

        # Track bulk creation lists for each media type
        self.bulk_media = defaultdict(list)

        # Track bulk update lists and their fields, for mutations against
        # objects that already exist in the database (a reused head object's
        # status completing, ratings/comments overwrites - see
        # _queue_update_if_persisted)
        self.bulk_update_media = defaultdict(list)
        self.update_fields_by_type = {}

        # Track media instances being created
        self.media_instances = defaultdict(lambda: defaultdict(list))

        # Track every distinct (source, media_id, season_number) -> set of
        # watched episode_numbers seen for that season, both pre-existing
        # and newly imported this run. A season is only ever completed by
        # comparing this against max_progress, never by checking whether the
        # single episode_number just processed happens to equal max_progress
        # - Trakt history can (and often does) supply episodes out of
        # broadcast order, so the finale is not necessarily the last entry
        # processed for a season.
        self._season_watched_numbers = defaultdict(set)
        for (
            media_id,
            source,
            season_number,
            episode_number,
            _end_date,
        ) in self.existing_episode_instances:
            self._season_watched_numbers[(source, media_id, season_number)].add(
                episode_number,
            )
        for (
            media_id,
            source,
            season_number,
            episode_number,
            _end_date,
        ) in self.existing_animeepisode_instances:
            self._season_watched_numbers[(source, media_id, season_number)].add(
                episode_number,
            )

        logger.info(
            "Initialized Trakt importer for user %s with mode %s",
            username,
            mode,
        )

    def _load_existing_watch_instances(self):
        """Load existing watch-instance keys, to dedupe history reconciliation."""
        self.existing_episode_instances = {
            (
                episode.item.media_id,
                episode.item.source,
                episode.item.season_number,
                episode.item.episode_number,
                episode.end_date,
            )
            for episode in app.models.Episode.objects.filter(
                related_season__user=self.user,
            ).select_related("item")
        }
        self.existing_movie_instances = {
            (movie.item.media_id, movie.item.source, movie.end_date)
            for movie in app.models.Movie.objects.filter(user=self.user).select_related(
                "item",
            )
        }
        self.existing_animemovie_instances = {
            (anime.item.media_id, anime.item.source, anime.end_date)
            for anime in app.models.Anime.objects.filter(user=self.user).select_related(
                "item",
            )
        }
        self.existing_animeepisode_instances = {
            (
                episode.item.media_id,
                episode.item.source,
                episode.item.season_number,
                episode.item.episode_number,
                episode.end_date,
            )
            for episode in app.models.AnimeEpisode.objects.filter(
                related_season__user=self.user,
            ).select_related("item")
        }

    def import_data(self):
        """Import all user data from Trakt."""
        self.process_history()
        self.process_watchlist()
        self.process_ratings()
        self.process_comments()

        helpers.cleanup_existing_media(self.to_delete, self.user)
        helpers.bulk_create_media(self.bulk_media, self.user)
        helpers.bulk_update_media(
            self.bulk_update_media,
            self.update_fields_by_type,
            self.user,
        )

        imported_counts = {
            media_type: len(media_list)
            for media_type, media_list in self.bulk_media.items()
        }
        deduplicated_messages = "\n".join(dict.fromkeys(self.warnings))

        return imported_counts, deduplicated_messages

    def _make_api_request(self, url):
        """Make a request to the Trakt API with proper headers."""
        headers = {
            "Content-Type": "application/json",
            "trakt-api-version": "2",
            "trakt-api-key": settings.TRAKT_API,
        }
        if self.refresh_token:
            try:
                # already made api_request before, so access_token is set
                headers["Authorization"] = f"Bearer {self.access_token}"
            except AttributeError:
                self.access_token = get_access_token(
                    self.refresh_token,
                    redirect_uri=self.redirect_uri,
                )
                headers["Authorization"] = f"Bearer {self.access_token}"
        return services.api_request(
            "TRAKT",
            "GET",
            url,
            headers=headers,
        )

    def _get_paginated_data(self, endpoint, item_type="items"):
        """Get paginated data from Trakt API."""
        page = 1
        all_data = []

        while True:
            url = f"{endpoint}?page={page}&limit={BULK_PAGE_SIZE}"

            try:
                page_data = self._make_api_request(url)
            except requests.exceptions.HTTPError as error:
                if error.response.status_code == requests.codes.not_found:
                    msg = (
                        f"User slug {self.username} not found. "
                        "User slug can be found in your Trakt profile URL."
                    )
                    raise MediaImportError(msg) from error

                if error.response.status_code == requests.codes.unauthorized:
                    msg = "This account is set to private, use OAuth import instead."
                    raise MediaImportError(msg) from error
                raise

            if not page_data:
                # We've reached the end of the data
                break

            all_data.extend(page_data)
            page += 1
            logger.info(
                "Retrieved page %s of %s for user %s (%s items)",
                page - 1,
                item_type,
                self.username,
                len(page_data),
            )

        logger.info(
            "Retrieved %s total %s for user %s",
            len(all_data),
            item_type,
            self.username,
        )
        return all_data

    def process_history(self):
        """Process watch history from Trakt."""
        logger.info("Importing watch history for user %s", self.username)
        history_endpoint = f"{self.user_base_url}/history"
        full_history = self._get_paginated_data(history_endpoint, "history entries")

        # Process in chronological order (oldest first)
        for entry in reversed(full_history):
            watched_at = entry["watched_at"]
            try:
                if entry["type"] == "movie":
                    logger.info(
                        "Processing movie %s watched at %s",
                        entry["movie"]["title"],
                        watched_at,
                    )
                    self.process_watched_movie(entry)
                elif entry["type"] == "episode":
                    logger.info(
                        "Processing episode %s S%sE%s watched at %s",
                        entry["show"]["title"],
                        entry["episode"]["season"],
                        entry["episode"]["number"],
                        watched_at,
                    )
                    self.process_watched_episode(entry)
            except Exception as e:
                msg = f"Error processing history entry: {entry}"
                raise MediaImportUnexpectedError(msg) from e

    def _get_tmdb_id(self, entry_data):
        """Extract TMDB ID from entry data."""
        if (
            "ids" in entry_data
            and "tmdb" in entry_data["ids"]
            and entry_data["ids"]["tmdb"]
        ):
            return str(entry_data["ids"]["tmdb"])

        self.warnings.append(
            f"{entry_data['title']}: No {Sources.TMDB.label} ID found.",
        )
        return None

    def _get_imdb_id(self, entry_data):
        """Extract IMDB ID from entry data, if any."""
        if (
            "ids" in entry_data
            and "imdb" in entry_data["ids"]
            and entry_data["ids"]["imdb"]
        ):
            return str(entry_data["ids"]["imdb"])
        return None

    def _get_tvdb_id(self, entry_data):
        """Extract TVDB ID from entry data, if any."""
        if (
            "ids" in entry_data
            and "tvdb" in entry_data["ids"]
            and entry_data["ids"]["tvdb"]
        ):
            return str(entry_data["ids"]["tvdb"])
        return None

    @property
    def mapping_data(self):
        """Lazily fetch AniBridge's TVDB<->MAL mapping data, once per run."""
        if self._mapping_data is None:
            self._mapping_data = anime_mappings.fetch_mapping_data()
        return self._mapping_data

    def _is_tvdb_anime(self, tvdb_id, season_number=None):
        """Return whether a Trakt show/season is anime, per the TVDB-MAL mapping.

        With a season number, checks that exact season. Without one (a
        whole-show entry), checks every season TVDB knows about for the
        series, since any mapped season means the show belongs in Anime.
        """
        if not (self.user.anime_enabled and tvdb_id):
            return False

        if season_number is not None:
            return anime_mappings.is_tvdb_anime_season(
                self.mapping_data,
                tvdb_id,
                season_number,
            )

        series_data = tvdb_provider.series(tvdb_id)
        if not series_data:
            return False

        return any(
            anime_mappings.is_tvdb_anime_season(
                self.mapping_data,
                tvdb_id,
                season["season_number"],
            )
            for season in series_data["related"]["seasons"]
        )

    def _is_anime_movie(self, tmdb_id, imdb_id):
        """Return whether a Trakt movie is anime, per the MAL/AniBridge mapping.

        Detection only - metadata still comes from TMDB, matching how
        _is_tvdb_anime is used purely to route TV shows/seasons while their
        metadata stays TVDB-sourced.
        """
        if not self.user.anime_enabled:
            return False

        mal_id, _ = anime_mappings.get_mal_id_from_tmdb_movie(
            self.mapping_data,
            tmdb_id,
        )
        if not mal_id and imdb_id:
            mal_id, _ = anime_mappings.get_mal_id_from_imdb(self.mapping_data, imdb_id)

        return bool(mal_id)

    def _get_metadata(
        self,
        media_type,
        media_id,
        title,
        season_number=None,
        source=Sources.TMDB.value,
    ):
        """Get metadata for a media item."""
        try:
            kwargs = {}
            if season_number is not None:
                kwargs["season_numbers"] = [season_number]

            return services.get_media_metadata(
                media_type,
                media_id,
                source,
                **kwargs,
            )
        except services.ProviderAPIError as error:
            if error.status_code == requests.codes.not_found:
                if media_type in SEASON_MEDIA_TYPES:
                    title = f"{title} S{season_number}"
                source_label = Sources(source).label
                self.warnings.append(
                    f"{title}: not found in {source_label} with ID {media_id}.",
                )
                return None
            raise

    def _get_or_create_item(
        self,
        media_type,
        tmdb_id,
        metadata,
        season_number=None,
        *,
        episode_number=None,
        source=Sources.TMDB.value,
    ):
        """Get or create an item in the database."""
        item_kwargs = {
            "media_id": tmdb_id,
            "source": source,
            "media_type": media_type,
        }

        if season_number is not None:
            item_kwargs["season_number"] = season_number

        if episode_number is not None:
            item_kwargs["episode_number"] = episode_number

        defaults = {
            "title": metadata["title"],
            "title_en": metadata.get("title_en", ""),
            "image": metadata["image"],
        }

        item, _ = app.models.Item.objects.update_or_create(
            **item_kwargs,
            defaults=defaults,
        )

        return item

    def _query_existing_head_object(
        self,
        media_type,
        model_class,
        tmdb_id,
        season_number=None,
        source=Sources.TMDB.value,
    ):
        """Query the database directly for an existing head object."""
        query = {
            "user": self.user,
            "item__media_id": tmdb_id,
            "item__source": source,
            "item__media_type": media_type,
        }
        if season_number is not None:
            query["item__season_number"] = season_number
        return model_class.objects.filter(**query).select_related("item").first()

    def _get_or_create_head_object(
        self,
        media_type,
        model_class,
        tmdb_id,
        metadata,
        defaults,
        *,
        history_date,
        season_number=None,
        source=Sources.TMDB.value,
    ):
        """Get or create a head object (TV/Season), reusing an existing row if found.

        In "new" mode, an existing database row is reused as-is (its fields are
        never overwritten by this method - only used for FK linking). In
        "overwrite" mode, the database is never queried: a fresh object is
        always built, since any existing row will be deleted later by
        cleanup_existing_media, and reusing it here would leave newly-created
        children (e.g. Episode rows) pointing at a soon-to-be-deleted parent.
        """
        key = f"{tmdb_id}" if season_number is None else f"{tmdb_id}:{season_number}"

        if key in self.media_instances[media_type]:
            return self.media_instances[media_type][key][0]

        existing = (
            self._query_existing_head_object(
                media_type,
                model_class,
                tmdb_id,
                season_number,
                source=source,
            )
            if self.mode == "new"
            else None
        )
        if existing:
            self.media_instances[media_type][key] = [existing]
            return existing

        item = self._get_or_create_item(
            media_type,
            tmdb_id,
            metadata,
            season_number,
            source=source,
        )
        media_obj = model_class(item=item, user=self.user, **defaults)
        helpers.backdate_media_instance(media_obj, media_type, history_date)
        self.bulk_media[media_type].append(media_obj)
        self.media_instances[media_type][key] = [media_obj]
        return media_obj

    def _queue_update_if_persisted(self, media_type, media_obj, *fields):
        """Queue a bulk update for fields just mutated on an already-persisted object.

        Mutating a fetched Django model instance's attributes never writes
        anything by itself. Freshly-built objects (pk is None) need no
        queuing here - they're already pending in self.bulk_media and
        bulk_create_media will write their current attribute values
        directly. Reused objects (pk is not None) need their mutated fields
        flushed explicitly, or the mutation is silently lost.
        """
        if media_obj.pk is None:
            return
        if media_obj not in self.bulk_update_media[media_type]:
            self.bulk_update_media[media_type].append(media_obj)
        self.update_fields_by_type[media_type] = sorted(
            set(self.update_fields_by_type.get(media_type, [])) | set(fields),
        )

    def process_watched_movie(self, entry):
        """Process a single movie watch event."""
        movie = entry["movie"]
        tmdb_id = self._get_tmdb_id(movie)
        if not tmdb_id:
            return

        if self._is_anime_movie(tmdb_id, self._get_imdb_id(movie)):
            self._process_watched_anime_movie(entry, tmdb_id)
            return

        watched_at = entry["watched_at"]
        watched_at_dt = parse_datetime(watched_at)

        if self.mode == "overwrite":
            helpers.should_process_media(
                self.existing_media,
                self.to_delete,
                MediaTypes.MOVIE.value,
                Sources.TMDB.value,
                tmdb_id,
                mode=self.mode,
            )
        else:
            dedup_key = (tmdb_id, Sources.TMDB.value, watched_at_dt)
            if dedup_key in self.existing_movie_instances:
                return
            self.existing_movie_instances.add(dedup_key)

        metadata = self._get_metadata(MediaTypes.MOVIE.value, tmdb_id, movie["title"])
        if not metadata:
            return

        item = self._get_or_create_item(MediaTypes.MOVIE.value, tmdb_id, metadata)

        key = f"{tmdb_id}"

        movie_obj = app.models.Movie(
            item=item,
            user=self.user,
            end_date=watched_at,
            status=Status.COMPLETED.value,
            progress=1,
        )
        helpers.backdate_media_instance(
            movie_obj,
            MediaTypes.MOVIE.value,
            watched_at_dt,
        )

        self.media_instances[MediaTypes.MOVIE.value][key].append(movie_obj)
        self.bulk_media[MediaTypes.MOVIE.value].append(movie_obj)

    def _process_watched_anime_movie(self, entry, tmdb_id):
        """Process a single anime movie watch event.

        Detection (routing here at all) is MAL/AniBridge-based - see
        _is_anime_movie - but metadata is fetched as a plain TMDB movie, then
        stored under the Anime media type. This matches how TVDB-native anime
        series/seasons source their metadata from TVDB rather than MAL.
        """
        movie = entry["movie"]
        watched_at = entry["watched_at"]
        watched_at_dt = parse_datetime(watched_at)

        if self.mode == "overwrite":
            helpers.should_process_media(
                self.existing_media,
                self.to_delete,
                MediaTypes.ANIME.value,
                Sources.TMDB.value,
                tmdb_id,
                mode=self.mode,
            )
        else:
            dedup_key = (tmdb_id, Sources.TMDB.value, watched_at_dt)
            if dedup_key in self.existing_animemovie_instances:
                return
            self.existing_animemovie_instances.add(dedup_key)

        metadata = self._get_metadata(MediaTypes.MOVIE.value, tmdb_id, movie["title"])
        if not metadata:
            return

        item = self._get_or_create_item(MediaTypes.ANIME.value, tmdb_id, metadata)

        key = f"{tmdb_id}"

        anime_obj = app.models.Anime(
            item=item,
            user=self.user,
            end_date=watched_at,
            status=Status.COMPLETED.value,
            progress=1,
        )
        helpers.backdate_media_instance(
            anime_obj,
            MediaTypes.ANIME.value,
            watched_at_dt,
        )

        self.media_instances[MediaTypes.ANIME.value][key].append(anime_obj)
        self.bulk_media[MediaTypes.ANIME.value].append(anime_obj)

    def _get_episode_image(self, episode_number, season_metadata):
        """Extract episode image URL from season metadata."""
        for episode in season_metadata["episodes"]:
            if episode["episode_number"] == episode_number:
                if episode.get("still_path"):
                    return f"https://image.tmdb.org/t/p/w500{episode['still_path']}"
                break
        return settings.IMG_NONE

    def process_watched_episode(self, entry):
        """Process a single episode watch event."""
        show = entry["show"]
        season_number = entry["episode"]["season"]
        episode_number = entry["episode"]["number"]

        tvdb_id = self._get_tvdb_id(show)
        if self._is_tvdb_anime(tvdb_id, season_number):
            self._process_watched_anime_episode(
                entry,
                tvdb_id,
                season_number,
                episode_number,
            )
            return

        tmdb_id = self._get_tmdb_id(show)
        if not tmdb_id:
            return

        watched_at = entry["watched_at"]
        watched_at_dt = parse_datetime(watched_at)

        if self.mode == "overwrite":
            helpers.should_process_media(
                self.existing_media,
                self.to_delete,
                MediaTypes.TV.value,
                Sources.TMDB.value,
                tmdb_id,
                mode=self.mode,
            )
        else:
            dedup_key = (
                tmdb_id,
                Sources.TMDB.value,
                season_number,
                episode_number,
                watched_at_dt,
            )
            if dedup_key in self.existing_episode_instances:
                return
            self.existing_episode_instances.add(dedup_key)

        # Get TV metadata
        tv_metadata = self._get_metadata(MediaTypes.TV.value, tmdb_id, show["title"])
        if not tv_metadata:
            return

        # Get Season metadata
        season_metadata = self._get_metadata(
            MediaTypes.SEASON.value,
            tmdb_id,
            show["title"],
            season_number,
        )
        if not season_metadata:
            return

        # Validate episode number exists in TMDB
        episode_exists = any(
            ep["episode_number"] == episode_number for ep in season_metadata["episodes"]
        )

        if not episode_exists:
            item_identifier = f"{show['title']} S{season_number}E{episode_number}"
            self.warnings.append(
                f"{item_identifier}: not found in {Sources.TMDB.label} "
                f"with ID {tmdb_id}.",
            )
            return

        self._season_watched_numbers[(Sources.TMDB.value, tmdb_id, season_number)].add(
            episode_number
        )

        episode_image = self._get_episode_image(episode_number, season_metadata)

        tv_obj = self._get_or_create_head_object(
            MediaTypes.TV.value,
            app.models.TV,
            tmdb_id,
            tv_metadata,
            {"status": Status.IN_PROGRESS.value},
            history_date=watched_at_dt,
        )

        season_obj = self._get_or_create_head_object(
            MediaTypes.SEASON.value,
            app.models.Season,
            tmdb_id,
            season_metadata,
            {"related_tv": tv_obj, "status": Status.IN_PROGRESS.value},
            history_date=watched_at_dt,
            season_number=season_number,
        )

        # Create Episode item and object
        episode_metadata = {
            "title": tv_metadata["title"],
            "image": episode_image,
        }
        episode_item = self._get_or_create_item(
            MediaTypes.EPISODE.value,
            tmdb_id,
            episode_metadata,
            season_number,
            episode_number=episode_number,
        )

        ep_key = f"{tmdb_id}:{season_number}:{episode_number}"

        episode_obj = app.models.Episode(
            item=episode_item,
            related_season=season_obj,
            end_date=watched_at,
        )
        episode_obj._history_date = watched_at_dt
        self.media_instances[MediaTypes.EPISODE.value][ep_key].append(episode_obj)
        self.bulk_media[MediaTypes.EPISODE.value].append(episode_obj)

        # Update status once every known episode of the season has been watched
        self._update_completion_status(
            season_obj,
            tv_obj,
            tmdb_id,
            season_number,
            season_metadata=season_metadata,
            tv_metadata=tv_metadata,
        )

    def _update_completion_status(
        self,
        season_obj,
        tv_obj,
        tmdb_id,
        season_number,
        *,
        season_metadata,
        tv_metadata,
    ):
        """Update completion status for season and TV show if applicable."""
        watched_numbers = self._season_watched_numbers[
            (Sources.TMDB.value, tmdb_id, season_number)
        ]
        if len(watched_numbers) >= season_metadata["max_progress"]:
            season_obj.status = Status.COMPLETED.value
            self._queue_update_if_persisted(
                MediaTypes.SEASON.value, season_obj, "status"
            )

            last_season = tv_metadata.get("last_episode_season")
            if last_season and last_season == season_number:
                tv_obj.status = Status.COMPLETED.value
                self._queue_update_if_persisted(MediaTypes.TV.value, tv_obj, "status")

    def _process_watched_anime_episode(
        self,
        entry,
        tvdb_id,
        season_number,
        episode_number,
    ):
        """Process a single TVDB-backed anime episode watch event."""
        show = entry["show"]
        watched_at = entry["watched_at"]
        watched_at_dt = parse_datetime(watched_at)

        if self.mode == "overwrite":
            helpers.should_process_media(
                self.existing_media,
                self.to_delete,
                MediaTypes.ANIME_SERIES.value,
                Sources.TVDB.value,
                tvdb_id,
                mode=self.mode,
            )
        else:
            dedup_key = (
                tvdb_id,
                Sources.TVDB.value,
                season_number,
                episode_number,
                watched_at_dt,
            )
            if dedup_key in self.existing_animeepisode_instances:
                return
            self.existing_animeepisode_instances.add(dedup_key)

        series_with_season_metadata = self._get_metadata(
            "anime_series_with_seasons",
            tvdb_id,
            show["title"],
            season_number,
            source=Sources.TVDB.value,
        )
        if not series_with_season_metadata:
            return

        season_metadata = series_with_season_metadata.get(f"season/{season_number}")
        if not season_metadata:
            self.warnings.append(
                f"{show['title']} S{season_number}: not found in "
                f"{Sources.TVDB.label} with ID {tvdb_id}.",
            )
            return

        episode_exists = any(
            ep["episode_number"] == episode_number for ep in season_metadata["episodes"]
        )
        if not episode_exists:
            item_identifier = f"{show['title']} S{season_number}E{episode_number}"
            self.warnings.append(
                f"{item_identifier}: not found in {Sources.TVDB.label} "
                f"with ID {tvdb_id}.",
            )
            return

        self._season_watched_numbers[(Sources.TVDB.value, tvdb_id, season_number)].add(
            episode_number
        )

        series_obj = self._get_or_create_head_object(
            MediaTypes.ANIME_SERIES.value,
            app.models.AnimeSeries,
            tvdb_id,
            series_with_season_metadata,
            {"status": Status.IN_PROGRESS.value},
            history_date=watched_at_dt,
            source=Sources.TVDB.value,
        )

        season_obj = self._get_or_create_head_object(
            MediaTypes.ANIME_SEASON.value,
            app.models.AnimeSeason,
            tvdb_id,
            season_metadata,
            {"related_series": series_obj, "status": Status.IN_PROGRESS.value},
            history_date=watched_at_dt,
            season_number=season_number,
            source=Sources.TVDB.value,
        )

        episode_image = next(
            (
                ep.get("image", settings.IMG_NONE)
                for ep in season_metadata["episodes"]
                if ep["episode_number"] == episode_number
            ),
            settings.IMG_NONE,
        )
        episode_metadata = {
            "title": series_with_season_metadata["title"],
            "image": episode_image,
        }
        episode_item = self._get_or_create_item(
            MediaTypes.ANIME_EPISODE.value,
            tvdb_id,
            episode_metadata,
            season_number,
            episode_number=episode_number,
            source=Sources.TVDB.value,
        )

        ep_key = f"tvdb:{tvdb_id}:{season_number}:{episode_number}"

        episode_obj = app.models.AnimeEpisode(
            item=episode_item,
            related_season=season_obj,
            end_date=watched_at,
        )
        episode_obj._history_date = watched_at_dt
        self.media_instances[MediaTypes.ANIME_EPISODE.value][ep_key].append(episode_obj)
        self.bulk_media[MediaTypes.ANIME_EPISODE.value].append(episode_obj)

        self._update_anime_completion_status(
            season_obj,
            series_obj,
            tvdb_id,
            season_number,
            season_metadata=season_metadata,
            series_metadata=series_with_season_metadata,
        )

    def _update_anime_completion_status(
        self,
        season_obj,
        series_obj,
        tvdb_id,
        season_number,
        *,
        season_metadata,
        series_metadata,
    ):
        """Update completion status for anime season and series if applicable."""
        watched_numbers = self._season_watched_numbers[
            (Sources.TVDB.value, tvdb_id, season_number)
        ]
        if len(watched_numbers) >= season_metadata["max_progress"]:
            season_obj.status = Status.COMPLETED.value
            self._queue_update_if_persisted(
                MediaTypes.ANIME_SEASON.value, season_obj, "status"
            )

            season_numbers = [
                season["season_number"]
                for season in series_metadata["related"]["seasons"]
                if season["season_number"] != 0
            ]
            if season_numbers and season_number == max(season_numbers):
                series_obj.status = Status.COMPLETED.value
                self._queue_update_if_persisted(
                    MediaTypes.ANIME_SERIES.value, series_obj, "status"
                )

    def process_watchlist(self):
        """Process watchlist from Trakt."""
        logger.info("Importing watchlist for user %s", self.username)
        watchlist_endpoint = f"{self.user_base_url}/watchlist"
        watchlist_data = self._make_api_request(watchlist_endpoint)

        for entry in watchlist_data:
            try:
                self._process_generic_entry(
                    entry,
                    "watchlist",
                    {"status": Status.PLANNING.value},
                )
            except Exception as e:
                msg = f"Error processing watchlist entry: {entry}"
                raise MediaImportUnexpectedError(msg) from e

    def process_ratings(self):
        """Process ratings from Trakt."""
        logger.info("Importing ratings for user %s", self.username)
        ratings_endpoint = f"{self.user_base_url}/ratings"
        ratings_data = self._make_api_request(ratings_endpoint)

        for entry in ratings_data:
            try:
                self._process_generic_entry(
                    entry,
                    "rating",
                    {"score": entry["rating"]},
                )
            except Exception as e:
                msg = f"Error processing rating entry: {entry}"
                raise MediaImportUnexpectedError(msg) from e

    def process_comments(self):
        """Process comments from Trakt."""
        logger.info("Importing comments for user %s", self.username)
        comments_endpoint = f"{self.user_base_url}/comments"
        full_comments = self._get_paginated_data(comments_endpoint, "comments")

        for entry in full_comments:
            try:
                self._process_generic_entry(
                    entry,
                    "comment",
                    {"notes": entry["comment"]["comment"]},
                )
            except Exception as e:
                msg = f"Error processing comment entry: {entry}"
                raise MediaImportUnexpectedError(msg) from e

    def _process_generic_entry(self, entry, entry_type, attribute_updates):
        """Process a generic entry (watchlist, rating, or comment)."""
        if entry["type"] == "movie":
            logger.info(
                "Processing movie %s for %s",
                entry["movie"]["title"],
                entry_type,
            )
            # Movies with Completed status (from ratings and comments)
            # should have progress=1
            status = attribute_updates.get("status", Status.COMPLETED.value)
            if status == Status.COMPLETED.value:
                attribute_updates["progress"] = 1

            self._process_media_item(
                entry,
                entry["movie"],
                MediaTypes.MOVIE.value,
                app.models.Movie,
                attribute_updates,
                entry_type=entry_type,
            )
        elif entry["type"] == "show":
            show = entry["show"]
            tvdb_id = self._get_tvdb_id(show)
            if self._is_tvdb_anime(tvdb_id):
                logger.info(
                    "Processing anime %s for %s",
                    show["title"],
                    entry_type,
                )
                self._process_media_item(
                    entry,
                    show,
                    MediaTypes.ANIME_SERIES.value,
                    app.models.AnimeSeries,
                    attribute_updates,
                    entry_type=entry_type,
                    source=Sources.TVDB.value,
                )
                return

            logger.info(
                "Processing show %s for %s",
                show["title"],
                entry_type,
            )
            self._process_media_item(
                entry,
                show,
                MediaTypes.TV.value,
                app.models.TV,
                attribute_updates,
                entry_type=entry_type,
            )
        elif entry["type"] == "season":
            show = entry["show"]
            season_number = entry["season"]["number"]
            tvdb_id = self._get_tvdb_id(show)
            if self._is_tvdb_anime(tvdb_id, season_number):
                logger.info(
                    "Processing anime season %s S%s for %s",
                    show["title"],
                    season_number,
                    entry_type,
                )
                self._process_media_item(
                    entry,
                    show,
                    MediaTypes.ANIME_SEASON.value,
                    app.models.AnimeSeason,
                    attribute_updates,
                    entry_type=entry_type,
                    season_number=season_number,
                    source=Sources.TVDB.value,
                )
                return

            logger.info(
                "Processing season %s S%s for %s",
                show["title"],
                season_number,
                entry_type,
            )
            self._process_media_item(
                entry,
                show,
                MediaTypes.SEASON.value,
                app.models.Season,
                attribute_updates,
                entry_type=entry_type,
                season_number=season_number,
            )

    def _get_provider_id(self, media_data, source):
        """Extract the provider ID matching the given source."""
        if source == Sources.TVDB.value:
            return self._get_tvdb_id(media_data)
        return self._get_tmdb_id(media_data)

    PARENT_TYPE_BY_SEASON_TYPE = {
        MediaTypes.SEASON.value: MediaTypes.TV.value,
        MediaTypes.ANIME_SEASON.value: MediaTypes.ANIME_SERIES.value,
    }

    def _attach_season_parent(
        self,
        media_type,
        media_id,
        media_data,
        updated_at,
        defaults,
    ):
        """Resolve and attach a season's parent head object (TV/AnimeSeries).

        No-op for non-season media types. Returns False if a season-level
        media type couldn't resolve its parent, signaling the caller to abort.
        """
        if media_type == MediaTypes.SEASON.value:
            parent_obj = self._get_tv_obj(media_id, media_data, updated_at)
            defaults["related_tv"] = parent_obj
        elif media_type == MediaTypes.ANIME_SEASON.value:
            parent_obj = self._get_anime_series_obj(media_id, media_data, updated_at)
            defaults["related_series"] = parent_obj
        else:
            return True
        return parent_obj is not None

    def _process_media_item(
        self,
        entry,
        media_data,
        media_type,
        model_class,
        defaults,
        *,
        entry_type,
        season_number=None,
        source=Sources.TMDB.value,
    ):
        """Process media items for watchlist, ratings, and comments.

        Watchlist entries keep the original skip-if-exists behavior (a
        watchlist import must never downgrade the status of an item the user
        has since progressed further on). Ratings and comments reconcile
        instead: in "new" mode, an existing row has its score/notes overwritten
        rather than being skipped. "overwrite" mode is unaffected either way -
        should_process_media's to_delete side effect still runs for it.
        """
        media_id = self._get_provider_id(media_data, source)
        if not media_id:
            return

        parent_type = self.PARENT_TYPE_BY_SEASON_TYPE.get(media_type, media_type)
        reconcile = entry_type != "watchlist" and self.mode == "new"

        if not reconcile and not helpers.should_process_media(
            self.existing_media,
            self.to_delete,
            parent_type,
            source,
            media_id,
            mode=self.mode,
        ):
            return

        metadata = self._get_metadata(
            media_type,
            media_id,
            media_data["title"],
            season_number,
            source=source,
        )
        if not metadata:
            return

        updated_at = parse_datetime(
            entry.get("listed_at")
            or entry.get("rated_at")
            or entry["comment"].get("updated_at"),
        )

        if not self._attach_season_parent(
            media_type,
            media_id,
            media_data,
            updated_at,
            defaults,
        ):
            return

        key = f"{media_id}"
        if media_type in SEASON_MEDIA_TYPES:
            key = f"{key}:{season_number}"

        if key in self.media_instances[media_type]:
            self._update_instance(media_type, key, defaults)
            return

        existing = (
            self._query_existing_head_object(
                media_type,
                model_class,
                media_id,
                season_number,
                source=source,
            )
            if reconcile
            else None
        )
        if existing:
            # existing is always a persisted DB row (from
            # _query_existing_head_object) - per Decision 4, a ratings/comments
            # reconciliation may only ever overwrite score/notes on it, never
            # status, progress, or other incidental fields in defaults.
            allowed_fields = RECONCILE_OVERWRITE_FIELDS & defaults.keys()
            for attr in allowed_fields:
                setattr(existing, attr, defaults[attr])
            self._queue_update_if_persisted(media_type, existing, *allowed_fields)
            self.media_instances[media_type][key] = [existing]
            return

        item = self._get_or_create_item(
            media_type,
            media_id,
            metadata,
            season_number,
            source=source,
        )
        media_obj = model_class(
            item=item,
            user=self.user,
            **defaults,
        )
        helpers.backdate_media_instance(media_obj, media_type, updated_at)
        self.bulk_media[media_type].append(media_obj)
        self.media_instances[media_type][key] = [media_obj]

    def _get_tv_obj(self, tmdb_id, media_data, updated_at):
        """Get or create a TV object for the given season."""
        tv_metadata = self._get_metadata(
            MediaTypes.TV.value,
            tmdb_id,
            media_data["title"],
        )
        if not tv_metadata:
            return None

        return self._get_or_create_head_object(
            MediaTypes.TV.value,
            app.models.TV,
            tmdb_id,
            tv_metadata,
            {"status": Status.IN_PROGRESS.value},
            history_date=updated_at,
        )

    def _get_anime_series_obj(self, tvdb_id, media_data, updated_at):
        """Get or create an AnimeSeries object for the given season."""
        series_metadata = self._get_metadata(
            MediaTypes.ANIME_SERIES.value,
            tvdb_id,
            media_data["title"],
            source=Sources.TVDB.value,
        )
        if not series_metadata:
            return None

        return self._get_or_create_head_object(
            MediaTypes.ANIME_SERIES.value,
            app.models.AnimeSeries,
            tvdb_id,
            series_metadata,
            {"status": Status.IN_PROGRESS.value},
            history_date=updated_at,
            source=Sources.TVDB.value,
        )

    def _update_instance(self, media_type, key, defaults):
        """Update the instance with new attributes.

        A cached instance may already be persisted (reused from the database
        earlier this run via _get_or_create_head_object/_query_existing_head_object)
        rather than pending creation - those need their mutated fields queued
        for bulk_update_media, since bulk_create_media will never write them.

        Per Decision 4, a persisted row may only have score/notes overwritten
        by this reconciliation path - status, progress, and other incidental
        fields in defaults must be left untouched. Freshly-built objects
        (pk is None, still pending creation via bulk_create_media) are
        unaffected by this restriction and get the full defaults applied.
        """
        for media_obj in self.media_instances[media_type][key]:
            if media_obj.pk is not None:
                allowed_fields = RECONCILE_OVERWRITE_FIELDS & defaults.keys()
                for attr in allowed_fields:
                    setattr(media_obj, attr, defaults[attr])
                self._queue_update_if_persisted(media_type, media_obj, *allowed_fields)
            else:
                for attr, value in defaults.items():
                    setattr(media_obj, attr, value)
                self._queue_update_if_persisted(media_type, media_obj, *defaults.keys())
