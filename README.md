<!-- --8<-- [start:docs-index-intro] -->

# Medialore

Medialore is a self-hosted tracker for everything you watch, read and play: movies, TV shows, anime, manga, games, books, comics, and board games.

*Your media. Your history. All in one place.*

<!-- --8<-- [end:docs-index-intro] -->

![Home with Continue, Timeline and Planning](docs/screenshots/home.png)

## Why

Streaming apps forget what you watched once a title leaves the catalogue, and every service only knows its own part of your history. Medialore keeps one record for all of it on your own server: what you are in the middle of, what you finished and when, what you thought of it, and what you want to get to next. Plex, Jellyfin and Emby can log plays for you, and imports bring over your history from Trakt, Simkl, MyAnimeList, AniList and others.

Medialore is a personal project and the sibling of [Tunelore](https://github.com/xinput/tunelore): the same design language, the same palette, its own emblem. It started as a fork of [Yamtrack](https://github.com/FuzzyGrim/Yamtrack) and was called Almanac until version 2.0.0. It has its own history and releases now and does not follow upstream. See [What is different from Yamtrack](#-what-is-different-from-yamtrack).

## Screenshots

All screenshots use a demo account. Titles, posters and descriptions come from the public metadata providers (TMDB, IGDB, Hardcover, MyAnimeList, BoardGameGeek).

| | |
|---|---|
| ![Movie library with status and score badges](docs/screenshots/library.png) | ![TV show page with seasons and your history](docs/screenshots/details.png) |
| ![Season page with episode list and progress](docs/screenshots/season.png) | ![Timeline grouped by month](docs/screenshots/timeline.png) |
| ![Statistics with activity heatmap and charts](docs/screenshots/statistics.png) | ![Discover with streaming rows for your services](docs/screenshots/discover.png) |
| ![Search across movies, shows, games, books and more](docs/screenshots/search.png) | ![Shared and personal lists](docs/screenshots/lists.png) |
| ![Import from Trakt, Simkl, MyAnimeList, AniList and more](docs/screenshots/import.png) | ![Home in the light theme](docs/screenshots/home-light.png) |

On a phone, Medialore installs as an app with a bottom tab bar:

<p align="center">
  <img src="docs/screenshots/mobile-home.png" alt="Home on a phone" width="250">
  <img src="docs/screenshots/mobile-details.png" alt="TV show page on a phone" width="250">
  <img src="docs/screenshots/mobile-library.png" alt="Movie library on a phone" width="250">
</p>

<!-- --8<-- [start:docs-index-body] -->

## ✨ Features

- 🎬 Track movies, TV shows, anime, manga, games, books, comics, and board games.
- 📺 Track every season and episode of a show; anime series use TVDB seasons and episodes, like TV.
- ⭐ Save score, status, progress, rewatches and rereads, start and end dates, and notes. Every change goes into a history.
- 🏠 A home page with Continue (next episode and a one-tap +1), Recently watched, and Planning. You choose the order of the sections.
- ▶️ A live Now Playing card while you watch in Plex or Jellyfin.
- ✏️ Custom entries for media no provider knows.
- 📂 Personal and shared lists.
- 📅 A release calendar (grid or list), also as an iCalendar (.ics) feed.
- 🔔 Release reminders as Web Push notifications or through Apprise (Discord, Telegram, ntfy, Slack, email and more).
- 📊 Statistics: activity, scores, time spent, and media types.
- 🦀 Automatic tracking from [Jellyfin](https://jellyfin.org/), [Plex](https://plex.tv/) and [Emby](https://emby.media/) webhooks and the [Silo plugin](https://github.com/xinput/silo-plugin-watchprovider-medialore), and requests from Seerr (Overseerr/Jellyseerr) as Planning.
- 📥 Imports from [Trakt](https://trakt.tv/), [Simkl](https://simkl.com/), [MyAnimeList](https://myanimelist.net/), [AniList](https://anilist.co/), [Kitsu](https://kitsu.app/), and Marquee, with periodic automatic imports. CSV export and import.
- 📱 An installable PWA: bottom tab bar on phones, offline page, update prompt, iOS launch screens. Light, dark and system themes.
- 👥 Several users with their own tracking. Login with a password, OIDC or 100+ social providers via django-allauth.
- 🐳 Docker deployment with SQLite or PostgreSQL.

## 🐳 Self-hosting with Docker Compose

You need a machine with Docker and Docker Compose. The image is built for `amd64` and `arm64`, so a Raspberry Pi 4/5 works too. Medialore runs as one container next to Redis; the database is SQLite by default, PostgreSQL is optional.

### 1. Start Medialore

```bash
mkdir medialore && cd medialore
curl -O https://raw.githubusercontent.com/xinput/medialore/main/docker-compose.yml
echo "SECRET=$(openssl rand -hex 32)" > .env
docker compose up -d
```

Open `http://<your-host>:8000` and register. The data lives in `./db` next to the Compose file.

- `SECRET` signs sessions and tokens. Medialore refuses to start without it, or with the old example value `longstring`. If you change it later, everyone is logged out and Trakt has to be connected again.
- Set `TZ` in `docker-compose.yml` to your time zone (for example `America/New_York`). Release dates, streaks and "today" depend on it.
- For PostgreSQL, use [`docker-compose.postgres.yml`](docker-compose.postgres.yml) instead and change the example database password.

### 2. Put it behind a domain (optional)

Point your reverse proxy (Caddy, Traefik, nginx, ...) at port 8000 and tell Medialore its public URL, otherwise logins and webhooks fail with `403 Forbidden`:

```yaml
    environment:
      - URLS=https://media.example.com
```

With Caddy, the whole proxy config is:

```text
media.example.com {
    reverse_proxy localhost:8000
}
```

Web Push notifications and installing the app on a phone need HTTPS.

### 3. First steps in the app

1. **Track something:** search from the sidebar (or the Search tab on a phone), open a title and set a status. TV seasons and episodes have their own progress.
2. **Import your history:** Settings › Import data. Trakt, Simkl, MyAnimeList, AniList, Kitsu, IMDb, Goodreads, HowLongToBeat, Steam and CSV are supported. Some need API keys; see [`docs/media-imports.md`](docs/media-imports.md).
3. **Connect your media server:** Settings › Integrations shows a webhook URL for Plex, Jellyfin and Emby, and setup for the Silo plugin. Plays then show up as Now Playing and are logged when you finish an episode or movie. Seerr (Overseerr/Jellyseerr) requests can land in Planning.
4. **Set up notifications:** Settings › Notifications for Web Push or any [Apprise](https://github.com/caronc/apprise) URL (Discord, Telegram, ntfy, email, ...).
5. **Close registration** once everyone has an account: `REGISTRATION=False`.

### Update

```bash
docker compose pull && docker compose up -d
```

Migrations run on start. Release notes are on the [releases page](https://github.com/xinput/medialore/releases).

### Back up

- **SQLite:** stop the container and copy the `db` folder, or run `sqlite3 db/db.sqlite3 ".backup medialore.sqlite3"` while it runs.
- **PostgreSQL:** `docker exec medialore-db pg_dump -U almanac almanac > medialore.sql`.
- Each user can also export their data as CSV under Settings › Export data and import it again.

Redis holds only caches and the task queue; it does not need a backup.

### Environment variables

The defaults work for a personal install. Things you may want to set:

| Variable | Purpose |
|---|---|
| `SECRET` | Required. Long random string. |
| `TZ` | Your time zone, for example `Europe/London`. |
| `URLS` | Public URL(s) behind a reverse proxy, comma-separated. |
| `REGISTRATION` | `False` closes sign-ups. |
| `TMDB_LANG` | Metadata language, for example `de` or `pt-BR`. |
| `IGDB_ID`, `IGDB_SECRET`, `HARDCOVER_API`, `COMICVINE_API` | Your own provider keys. The bundled defaults are shared and rate limited. |
| `SOCIALACCOUNT_PROVIDERS`, `SOCIAL_PROVIDERS` | OIDC or social login, see [`docs/social-auth.md`](docs/social-auth.md). |

The full list is in [`docs/env-variables.md`](docs/env-variables.md); more setup notes are in [`docs/setup.md`](docs/setup.md) and [`docs/administration.md`](docs/administration.md).

### Troubleshooting

- **`403 Forbidden` after logging in or saving:** `URLS` does not match the address in your browser (protocol included, no trailing slash).
- **Container exits right away:** check `docker logs medialore`. A missing or default `SECRET` is the most common cause.
- **Search for games or books returns errors:** the shared default keys hit their rate limit. Set your own `IGDB_ID`/`IGDB_SECRET` or `HARDCOVER_API`.
- **Plays from Plex, Jellyfin or Emby do not show up:** the webhook URL must be reachable from the media server. For Plex, the Plex username must be listed under Settings › Integrations › Plex Usernames.
- **Old icon after an update on iOS:** remove the app from the home screen and add it again.

## 💻 Development

Development setup, tests and the release flow are described in [`docs/development.md`](docs/development.md). In short:

```bash
uv sync
cd src && uv run pytest -n auto
```

## 🔀 What is different from Yamtrack

Medialore was forked from Yamtrack `dev` at commit [`32f47fe`](https://github.com/FuzzyGrim/Yamtrack/commit/32f47fed) ("add time-to-beat stats to game details page", 2026-05-29, Yamtrack v0.25.3). The fork was imported as one squashed commit, so it shares no git history with upstream. Compared to that commit, Medialore changes about 720 files (about +70,000 / −7,200 lines, including tests, recorded API fixtures and design docs). Versioning restarted at 1.0.0; 2.0.0 is the rename to Medialore.

### 🏷️ Name and identity

- Yamtrack became Almanac (1.0), then Medialore (2.0.0). Container names are `medialore` / `medialore-redis`, the image is `ghcr.io/xinput/medialore`.
- Paths inside the container stay `/almanac` and the PostgreSQL defaults stay `almanac`, so existing volumes and databases keep working.
- Environment variables: `MEDIALORE_AUTO_LOGIN_USERNAME`, `MEDIALORE_IPV6_ENABLED`. The 1.x names `ALMANAC_*` still work until 3.0. Yamtrack `.env` files need `YAMTRACK_*` renamed.
- Identity shared with Tunelore: the Tunelore palette (teal `#00E5AB` to blue `#3B82F6` on `#0B0F14`), the reel-planet emblem and the MEDIALORE wordmark with the three-bar gradient E. The SVG masters are in `assets/`; favicons, PWA icons and iOS launch images are rendered from them (`scripts/generate_favicon_assets.py`).

### 🎨 Design, themes and PWA

- A full redesign: tonal surfaces instead of shadows, Manrope for headings and numbers, Inter for text (both self-hosted, no Google Fonts), one teal-to-blue gradient for primary actions.
- Light, dark and system themes. Every template uses CSS tokens instead of hard-coded colours, and the theme is applied before the first paint.
- Phones: a five-tab bar (Home, Library, Search, Calendar, More) replaces the drawer, touch targets are 44 px, and pages never get wider than the screen. Zoom stays allowed.
- PWA: working shortcuts, an offline page, a network-first service worker with an update prompt, an install card on Home (with Add to Home Screen steps on iOS), iOS launch images and pull-to-refresh in the installed app.
- A service worker kill switch at `/sw.js` and a `workbox-*.js` stub remove stale workers from older deployments.

### 🏠 Home

- **Continue** shows in-progress seasons with the next episode's title and a +1 button that logs the next episode, chapter or page without opening the item.
- **Recently watched** is one rail across all media types, sorted by the real watch date. Each episode is its own card with its still and title; rewatches get a "Rewatching" badge. "See all" opens `/recently-watched`.
- **Planning** is one rail across media types (games excluded).
- Users can reorder the home sections in Preferences.
- **Now Playing**: Plex, Jellyfin and Silo drive a live "playing / paused" card per user.
- Home renders from cached metadata only, so it opens fast after the cache expired; missing episode names load after the page.

### 🎌 Anime: TVDB-backed series

Yamtrack tracks anime as flat MyAnimeList entries (one entry per MAL season or cour). Medialore adds a TVDB-backed anime model that mirrors TV shows:

- New media types `animeseries`, `animeseason` and `animeepisode`, with their own models, history, preferences and calendar support.
- TVDB is a full metadata provider: search, series, seasons (official order), episodes, genres, studios, runtime, links and translations.
- MAL score, source and broadcast data are merged onto TVDB seasons when an [AniBridge](https://github.com/anibridge/anibridge-mappings) mapping exists.
- `/<username>/anime` shows MAL anime, TVDB anime series and anime movies on one page; the movies section can be collapsed.
- AniBridge data detects anime wherever media enters: webhooks, Trakt and IMDb imports, and manual tracking of TMDB movies. Anime movies use TMDB metadata, not MAL.

### 🌐 Title language

- Items store an English title (`Item.title_en`) next to the title in the instance language (`TMDB_LANG`).
- A per-user **Title language** preference (instance default or English) picks the title for movies, TV and anime movies.
- TVDB anime titles use translations in the instance language with English fallback, and they refresh instead of freezing on creation.

### 🔌 Integrations

- **Silo** (new): the [Silo plugin](https://github.com/xinput/silo-plugin-watchprovider-medialore) posts playback to `/webhook/silo/<token>`. Watches are dated when they happened, and Silo's retries are not logged twice. Silo also imports your Medialore history and resume points from `/webhook/silo/<token>/state`, and titles marked watched in Silo are logged here. Resume points come from where you stopped in Silo, Jellyfin or Plex.
- **Seerr webhook** (new): approved requests become Planning items, at `/webhook/seerr/<token>` with the same per-user token as the media-server webhooks.
- **Plex, Jellyfin, Emby**: TVDB anime episodes, anime movie detection, Now Playing (Plex and Jellyfin), and no repeated completion toast when you rewatch a finished show.
- **Trakt import**: largely rewritten. It reconciles watch history without duplicates, reuses existing TV and season rows, imports anime into TVDB anime series and detects anime movies.
- **Marquee import** (new, `manage.py marquee_to_csv`).
- **Imports in general**: history and `progressed_at` use the real watch date, not the import time; CSV movies no longer land at progress 0.
- **IGDB**: new and niche games are no longer buried by popularity sorting; empty results are not cached for 24 hours.

### 🔔 Notifications

- **Web Push** (new) next to Apprise: per-user opt-in, subscription management and a test button. VAPID keys are created on the first start and stored in the database; `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` (or `*_FILE` secrets) override them, and `manage.py generate_vapid_keys` prints a new pair.
- Subscribing on iOS no longer hangs, and status shows on the page instead of in `alert()`.

### 📝 Tracking

- A score belongs to the media, not to each rewatch; statistics do not count rewatch ratings twice.
- "Use release date" shortcuts for games and manual movie entries; manual movies backfill the start date from the runtime.
- Backdating a completed track keeps the given date.
- A per-user **Hide specials** preference hides season 0.
- Episode plays can be deleted from the Track Episode dialog and from Activity History.

### 📊 Statistics

- Shows and seasons count once ("Shows", "Anime Shows"), and scores are deduplicated across rewatches.
- Date filters work for media whose dates come from episodes.
- An activity heatmap with streaks, charts by media type, status and score, and top rated.
- Charts follow the light and dark themes.

### 🛠️ Maintenance commands

Most are one-off repairs for data from earlier bugs or from the flat anime model.

| Command | Purpose |
|---|---|
| `migrate_anime_to_series` | Move flat MAL `Anime` rows into AnimeSeries/AnimeSeason/AnimeEpisode. |
| `migrate_anime_movies` | Move `Movie` rows that are anime into `anime`. |
| `restore_anime_movies_from_export` | Restore anime movie rows lost by an earlier lossy migration. |
| `audit_anime_mal_mapping`, `diagnose_anime_movie_links` | Read-only reports on anime mapping problems. |
| `backfill_title_translations`, `backfill_anime_series_titles` | Backfill `title_en` and normalize TMDB/TVDB titles. |
| `repair_progressed_at` | Fix `progressed_at` values stamped with an import's run time. |
| `repair_movie_progress` | Set `progress=1` on completed movies stuck at 0. |
| `reconcile_stuck_season_completion` | Complete in-progress seasons whose episodes are all watched. |
| `sync_repeat_scores` | Reconcile different scores across rewatch rows of the same media. |
| `generate_vapid_keys` | Print a VAPID key pair for Web Push. |
| `ensure_vapid_keys` | Create and store a VAPID key pair unless one is configured (runs on container start). |
| `marquee_to_csv` | Convert a Marquee export to CSV. |

### 🚀 Deployment and CI

- Image: `ghcr.io/xinput/medialore:latest`. Copy the compose files from this repo, not from upstream.
- Every push to `main` that changes code runs CI, then bumps the patch version, tags it, creates a GitHub release and builds the image (`.github/workflows/release.yml`). Images are built only for version tags.
- All workflows run on GitHub-hosted runners (`ubuntu-latest`).
- Gunicorn runs three workers by default (`WEB_CONCURRENCY`).
- Upstream workflows removed: app tests, docs build, CodeQL and the stale-issue bot. Dependabot runs monthly.
- Docs dependencies (`mike`, `zensical`) are outside the default `uv sync` group.

### ⏳ Upstream changes not in Medialore

Medialore does not follow upstream. Yamtrack changes after the fork point (v0.25.3 → v0.26.3 at the time of writing) are **not** included unless they were reimplemented. Notable ones:

- Journal page, and a media details page with section tabs.
- Trakt import from an export zip file.
- Option to hide "Upcoming" episodes from the home page.
- Configurable internal port and PostgreSQL connection pool size.
- SQLite configured for concurrent writes (fixes "database is locked" during imports).
- In-place htmx updates for media and episode edits, and a "no date" option when tracking episodes.
- Search in media notes, TV poster fallback for seasons without an image, and several Goodreads, Jellyfin, timezone and migration fixes.

To see the current difference:

```bash
git remote add upstream https://github.com/FuzzyGrim/Yamtrack.git
git fetch upstream
git log --oneline 32f47fed..upstream/dev   # upstream changes since the fork
git diff --stat 32f47fed HEAD              # Medialore changes since the fork
```

## 📜 Credits and license

Medialore builds on [Yamtrack](https://github.com/FuzzyGrim/Yamtrack) by FuzzyGrim and its contributors. Metadata comes from [TMDB](https://www.themoviedb.org/), [TheTVDB](https://thetvdb.com/), [MyAnimeList](https://myanimelist.net/), [MangaUpdates](https://www.mangaupdates.com/), [IGDB](https://www.igdb.com/), [Hardcover](https://hardcover.app/), [Open Library](https://openlibrary.org/), [Comic Vine](https://comicvine.gamespot.com/) and [BoardGameGeek](https://boardgamegeek.com/); anime mappings come from [AniBridge](https://github.com/anibridge/anibridge-mappings). This product uses the TMDB API but is not endorsed or certified by TMDB.

Licensed under the [GNU Affero General Public License v3.0](LICENSE), like Yamtrack.
