<!-- --8<-- [start:docs-index-intro] -->

# Medialore

Medialore is a self hosted media tracker for movies, tv shows, anime, manga, video games, books, comics, and board games.

<!-- --8<-- [end:docs-index-intro] -->

Personal fork — originally based on [Yamtrack](https://github.com/FuzzyGrim/Yamtrack), now diverged enough (TVDB-backed anime support, Plex/Jellyfin/Emby webhook rewrites, EN/DE translations, dashboard rework, and more) to run as its own project. Private, not maintained for outside use. See [What is different from Yamtrack](#-what-is-different-from-yamtrack) for the full breakdown.

<!-- --8<-- [start:docs-index-body] -->

## ✨ Features

- 🎬 Track movies, tv shows, anime, manga, games, books, comics, and board games.
- 📺 Track each season of a tv show individually and episodes watched.
- ⭐ Save score, status, progress, repeats (rewatches, rereads...), start and end dates, or write a note.
- 📈 Keep a tracking history with each action with a media, such as when you added it, when you started it, when you started watching it again, etc.
- ✏️ Create custom media entries, for niche media that cannot be found by the supported APIs.
- 📂 Create personal lists to organize your media for any purpose, add other members to collaborate on your lists.
- 📅 Keep up with your upcoming media with a calendar, which can be subscribed to in external applications using a iCalendar (.ics) URL.
- 🔔 Receive notifications of upcoming releases via Apprise (supports Discord, Telegram, ntfy, Slack, email, and many more).
- 🐳 Easy deployment with Docker via docker-compose with SQLite or PostgreSQL.
- 👥 Multi-users functionality allowing individual accounts with personalized tracking.
- 🔑 Flexible authentication options including OIDC and 100+ social providers (Google, GitHub, Discord, etc.) via django-allauth.
- 🦀 Integration with [Jellyfin](https://jellyfin.org/), [Plex](https://plex.tv/) and [Emby](https://emby.media/) to automatically track new media watched.
- 📥 Import from [Trakt](https://trakt.tv/), [Simkl](https://simkl.com/), [MyAnimeList](https://myanimelist.net/), [AniList](https://anilist.co/) and [Kitsu](https://kitsu.app/) with support for periodic automatic imports.
- 📊 Export all your tracked media to a CSV file and import it back.

## 🐳 Installing with Docker

Update the environment values in `docker-compose.yml`, then start Medialore:

```bash
docker compose up -d
```

The default Compose file uses SQLite, which is enough for most personal installs. For full SQLite, PostgreSQL, and reverse proxy setup instructions, see [`docs/setup.md`](docs/setup.md).

## 💻 Development

Development instructions are available in [`docs/development.md`](docs/development.md).

## 🔀 What is different from Yamtrack

Medialore was forked from Yamtrack `dev` at commit [`32f47fe`](https://github.com/FuzzyGrim/Yamtrack/commit/32f47fed) ("add time-to-beat stats to game details page", 2026-05-29, Yamtrack v0.25.3). The fork was imported as a single squashed commit, so there is no shared git history with upstream. Compared to that base, Medialore changes roughly 330 files (about +46,000 / −3,400 lines, including tests and design docs). Medialore versioning restarted at 1.0.0.

### 🏷️ Branding and identity

- Renamed from Yamtrack to Almanac (1.0), then to Medialore (2.0.0): settings, templates, container names (`medialore`, `medialore-redis`), the image (`ghcr.io/xinput/medialore`) and docs. Docker paths stay `/almanac` (`/yamtrack` → `/almanac` in 1.0) and the Postgres defaults stay `almanac`, so existing volumes and databases keep working.
- Environment variables: `MEDIALORE_AUTO_LOGIN_USERNAME` and `MEDIALORE_IPV6_ENABLED`. The 1.x names `ALMANAC_AUTO_LOGIN_USERNAME` and `ALMANAC_IPV6_ENABLED` still work as aliases until 3.0. Existing Yamtrack `.env` files need `YAMTRACK_*` renamed.
- Medialore identity shared with Tunelore: the Tunelore palette (teal `#00E5AB` to blue `#3B82F6` on `#0B0F14`), the reel-planet emblem and the MEDIALORE wordmark with the gradient E (`assets/`). Favicon, PWA icons and iOS launch images are rendered from the SVG masters (`scripts/generate_favicon_assets.py`). The Google Fonts dependency is gone.
- Full visual redesign with tonal surfaces, pill buttons, hover underline on cards instead of the fold mark, and shared `btn-primary` / `btn-secondary` / `btn-danger` button styles.

### 🎨 Themes and UI

- Theme switcher with Light, Dark and System modes. Every template uses CSS theme tokens instead of hard-coded Tailwind colors (`scripts/migrate_theme_tokens.py` did the migration), with no flash of the wrong theme on load.
- Mobile and PWA fixes: pull-to-refresh in the installed PWA (`pullToRefresh.js`), no pinch-zoom or iOS auto-zoom on input focus, correct iOS status bar color, and preferences rows that no longer overflow on narrow screens.
- A service worker kill switch at `/sw.js` and a `workbox-*.js` stub unregister stale service workers left over from older deployments.
- Toasts no longer show twice for persistent messages.

### 🏠 Dashboard (home page)

- **Recently Watched** is a new section. It is one flat list across all media types, sorted by the real watch date.
  - Each watched episode is its own card, with the episode thumbnail, episode title and season progress bar.
  - Rewatches get a "Rewatching" badge, so a rewatch does not look like a show you barely started.
  - The section is paginated, and "Load all" opens a dedicated `/recently-watched` page.
- **In Progress** and **Planning** are also single flat lists instead of one sub-section per media type. In Progress only shows seasons (TV and anime), not whole shows.
- Games are excluded from Planning and Recently Watched.
- **Now Playing** banner: Plex webhooks drive a live "currently playing / paused" card for each user (`NowPlaying` model, `/now_playing` endpoint).

### 🎌 Anime: TVDB-backed series

Yamtrack tracks anime as flat MyAnimeList entries (one entry per MAL season/cour). Medialore adds a TVDB-backed anime model that mirrors TV shows:

- New media types `animeseries`, `animeseason` and `animeepisode`, with their own models, history tables, preferences (enabled / layout / sort / status) and calendar support (`events/calendar/anime_series.py`).
- TVDB is a full metadata provider: search, series, seasons (official ordering only), episodes, genres, studios, runtime, external links and translations.
- MAL score, source and broadcast data are merged onto TVDB seasons when an [AniBridge](https://github.com/anibridge/anibridge-mappings) mapping exists.
- `/username/anime` shows flat MAL anime, TVDB anime series and anime movies on one merged page.
- Release calendar and notifications handle anime series the same way as TV: a dropped season stops events for that season and later ones.

**Anime detection.** Medialore uses AniBridge mapping data (TVDB, TMDB, IMDb and AniDB to MAL) to detect anime wherever media enters the system:

- Plex, Jellyfin and Emby webhooks route TVDB anime episodes to the new anime models and anime movies to `anime` instead of `movie`.
- Trakt and IMDb imports detect anime shows and anime movies.
- Manually tracking a TMDB movie that is actually anime reclassifies it automatically.
- Anime movies use TMDB metadata, not MAL.

### 🌐 Title language

- Items store an English title (`Item.title_en`) from TMDB translations, next to the title in the instance language (`TMDB_LANG`).
- A per-user **Title language** preference (Instance default / English) controls which title is shown for movies, TV and anime movies.
- TVDB anime titles use TVDB translations in the instance language, with English fallback, and refresh instead of freezing on creation.

### 🔌 Integrations

- **Seerr (Overseerr/Jellyseerr) webhook** (new): approved requests (`MEDIA_APPROVED`, `MEDIA_AUTO_APPROVED`) are added as Planning. It uses the same per-user token as the Plex/Jellyfin/Emby webhooks: `/webhook/seerr/<token>`. Anime detection applies here too.
- **Plex/Jellyfin/Emby webhooks**: TVDB anime episode handling, anime movie detection, Now Playing updates (Plex and Jellyfin), and a fix so rewatching a completed show does not re-fire the completion toast.
- **Trakt import**: largely rewritten (about 870 changed lines). It reconciles watch history without duplicating existing watches, reuses existing TV/season rows, imports anime episodes into TVDB anime series, and detects anime movies.
- **Marquee import** (new): `manage.py marquee_to_csv` converts a Marquee JSON export into the native CSV import format.
- **Imports in general**: `progressed_at` and history are backdated to the real watch date instead of the import run time. CSV-imported movies no longer land at `progress=0`.
- **IGDB**: new and niche games are no longer buried by popularity sorting, and empty search results are not cached for 24 hours.

### 🔔 Notifications

- **Web Push** notifications (new) in addition to Apprise: per-user opt-in, browser subscription management, a test button, and VAPID keys that are created automatically on the first container start and stored in the database. To use your own keys instead, set `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` (or `*_FILE` secrets); `manage.py generate_vapid_keys` prints a new pair. `VAPID_SUBJECT` defaults to the `BASE_URL` origin.
- Push subscribe/unsubscribe no longer hangs on iOS and shows status on the page instead of `alert()`.

### 📝 Tracking behavior

- A score belongs to the media, not to each rewatch. Rewatch rows share one score, the detail page shows the right one, and statistics do not count rewatch ratings twice.
- "Use release date" shortcuts for games (start and end date) and manual movie entries. Manual movie entries backfill `start_date` from the runtime.
- Manually backdating a completed track keeps the given date instead of showing "watched today".
- New per-user **Hide specials** preference hides season 0 from season lists and the season switcher.
- Progress bars and badges fixed for movies and anime movies (no episode +/- control or episode badge on movie cards).

### 📊 Statistics

- Media type distribution groups TV + Season and Anime Series + Anime Season into single "Shows" / "Anime Shows" slices instead of double counting.
- Top rated and score distribution are deduplicated across rewatches.
- Date-range filtering works for media whose dates are computed from episodes.
- Chart colors work in the light theme, and small pie slice labels no longer overlap.

### 🛠️ Maintenance commands

Medialore adds management commands for data migration and repair. They are mostly one-off fixes for data created by earlier bugs or by the flat anime model:

| Command | Purpose |
|---|---|
| `migrate_anime_to_series` | Migrate flat MAL `Anime` rows into AnimeSeries/AnimeSeason/AnimeEpisode. |
| `migrate_anime_movies` | Move `Movie` rows that are anime into `anime`. |
| `restore_anime_movies_from_export` | Restore anime movie rows lost by an earlier lossy migration. |
| `audit_anime_mal_mapping`, `diagnose_anime_movie_links` | Read-only reports on anime mapping problems. |
| `backfill_title_translations`, `backfill_anime_series_titles` | Backfill `title_en` and normalize TMDB/TVDB titles. |
| `repair_progressed_at` | Fix `progressed_at` values stamped with an import's run time. |
| `repair_movie_progress` | Set `progress=1` on completed movies stuck at 0. |
| `reconcile_stuck_season_completion` | Complete in-progress seasons whose episodes are all watched. |
| `sync_repeat_scores` | Reconcile different scores across rewatch rows of the same media. |
| `generate_vapid_keys` | Generate a VAPID key pair for Web Push. |
| `ensure_vapid_keys` | Create and store a VAPID key pair unless one is configured (runs on container start). |
| `marquee_to_csv` | Convert a Marquee export to CSV. |

### 🚀 Deployment and CI

- Docker image is `ghcr.io/xinput/medialore:latest`. The compose files pull `:latest`, and the setup docs say to copy the compose files from this repo instead of downloading them from upstream.
- Every push to `main` auto-bumps the patch version, tags it, creates a GitHub release and builds the Docker image (`.github/workflows/release.yml`). Image builds run only on version tags. An optional self-hosted runner workflow exists but is paused.
- Removed upstream workflows: app tests, docs build, CodeQL and stale-issue bot. Dependabot runs weekly instead of daily.
- Docs dependencies (`mike`, `zensical`) are out of the default `uv sync` group. The Docker builder stage installs `git` for `uv sync --locked`.
- Ruff config: `CPY` rule ignored, lint backlog cleared, and trailing optional positional arguments made keyword-only across the codebase.

### ⏳ Upstream changes not in Medialore

Medialore does not track upstream. Yamtrack changes after the fork point (v0.25.3 → v0.26.3 at the time of writing) are **not** included unless reimplemented. Notable ones:

- Journal page, and a media details page redesigned with section tabs.
- Trakt import from an export zip file.
- Option to hide "Upcoming" episodes from the home page.
- Configurable internal port and Postgres connection pool size.
- SQLite configured for concurrent writes (fixes import "database is locked").
- In-place htmx updates for media and episode edits, and a "no date" option when tracking episodes.
- Search in media notes, TV poster fallback for seasons without an image, and several Goodreads, Jellyfin, timezone and migration fixes.

To see the current upstream difference:

```bash
git remote add upstream https://github.com/FuzzyGrim/Yamtrack.git
git fetch upstream
git log --oneline 32f47fed..upstream/dev   # upstream changes since the fork
git diff --stat 32f47fed HEAD              # Medialore changes since the fork
```
