<!-- --8<-- [start:docs-index-intro] -->

# Medialore

Medialore is a self-hosted tracker for everything you watch, read, play and attend: movies, TV shows, anime, manga, games, books, comics, board games and concerts.

*Your media. Your history. All in one place.*

<!-- --8<-- [end:docs-index-intro] -->

Medialore is a personal project and the sibling of Tunelore: the same design language, the same palette, its own emblem. It started as a fork of [Yamtrack](https://github.com/FuzzyGrim/Yamtrack) and was called Almanac until version 2.0.0. It has its own history and releases now and does not follow upstream. See [What is different from Yamtrack](#-what-is-different-from-yamtrack).

<!-- --8<-- [start:docs-index-body] -->

## ✨ Features

- 🎬 Track movies, TV shows, anime, manga, games, books, comics, board games and concerts.
- 📺 Track every season and episode of a show; anime series use TVDB seasons and episodes, like TV.
- 🎤 Track concerts and festivals: find upcoming shows on Eventim, past shows and setlists on setlist.fm, with posters, a "did you go?" prompt after the show and concert statistics.
- ⭐ Save score, status, progress, rewatches and rereads, start and end dates, and notes. Every change goes into a history.
- 🏠 A home page with Continue (next episode and a one-tap +1), Recently watched, Planning and Upcoming concerts. You choose the order of the sections.
- ▶️ A live Now Playing card while you watch in Plex or Jellyfin.
- ✏️ Custom entries for media no provider knows.
- 📂 Personal and shared lists.
- 📅 A release calendar (grid or list), also as an iCalendar (.ics) feed.
- 🔔 Release reminders as Web Push notifications or through Apprise (Discord, Telegram, ntfy, Slack, email and more).
- 📊 Statistics: activity, scores, time spent, media types and concerts.
- 🦀 Automatic tracking from [Jellyfin](https://jellyfin.org/), [Plex](https://plex.tv/) and [Emby](https://emby.media/) webhooks, and requests from Seerr (Overseerr/Jellyseerr) as Planning.
- 📥 Imports from [Trakt](https://trakt.tv/), [Simkl](https://simkl.com/), [MyAnimeList](https://myanimelist.net/), [AniList](https://anilist.co/), [Kitsu](https://kitsu.app/), setlist.fm and Marquee, with periodic automatic imports. CSV export and import.
- 📱 An installable PWA: bottom tab bar on phones, offline page, update prompt, iOS launch screens. Light, dark and system themes.
- 👥 Several users with their own tracking. Login with a password, OIDC or 100+ social providers via django-allauth.
- 🐳 Docker deployment with SQLite or PostgreSQL.

## 🐳 Installing with Docker

Copy `docker-compose.yml` from this repo, set the environment values, then start Medialore:

```bash
docker compose up -d
```

The default Compose file uses SQLite, which is enough for most personal installs. For SQLite, PostgreSQL, reverse proxy and concert setup, see [`docs/setup.md`](docs/setup.md) and [`docs/env-variables.md`](docs/env-variables.md).

**Upgrading from Almanac 1.x:** the image is now `ghcr.io/xinput/medialore`. Data paths and database names did not change. With the bundled compose file, run `docker compose up -d --remove-orphans` once (details in [`docs/setup.md`](docs/setup.md#upgrading-from-almanac-1x)). On iOS, remove the home-screen app and add it again to get the new icon.

## 💻 Development

Development instructions are in [`docs/development.md`](docs/development.md).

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
- **Planning** is one rail across media types (games excluded). **Upcoming concerts** lists the shows you plan to attend.
- Users can reorder the home sections in Preferences.
- **Now Playing**: Plex and Jellyfin webhooks drive a live "playing / paused" card per user.
- Home renders from cached metadata only, so it opens fast after the cache expired; missing episode names load after the page.

### 🎤 Concerts (new media type)

- One item per show or festival, with all artists, setlists, venue and poster.
- One search box queries Eventim (upcoming) and setlist.fm (past) together, limited to your home area by default.
- Setlists are synced after the show and nightly; festival stages are detected and can be hidden.
- After the date, Medialore asks whether you went. Concerts appear in the calendar, the daily digest, Home and Statistics.
- Posters come from Eventim or a web image search (optional [degoog](https://github.com/degoog-org/degoog)), or you upload your own. They are stored on a volume (`CONCERT_POSTER_DIR`).
- Import attended concerts from your setlist.fm history. A weekly task refreshes Eventim data.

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

- **Seerr webhook** (new): approved requests become Planning items, at `/webhook/seerr/<token>` with the same per-user token as the media-server webhooks.
- **Plex, Jellyfin, Emby**: TVDB anime episodes, anime movie detection, Now Playing (Plex and Jellyfin), and no repeated completion toast when you rewatch a finished show.
- **Trakt import**: largely rewritten. It reconciles watch history without duplicates, reuses existing TV and season rows, imports anime into TVDB anime series and detects anime movies.
- **setlist.fm import** (new) for attended concerts, and **Marquee import** (new, `manage.py marquee_to_csv`).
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
- An activity heatmap with streaks, charts by media type, status and score, top rated, and a concerts section.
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
| `repair_concert_posters` | Re-download concert posters missing from the poster directory. |
| `generate_vapid_keys` | Print a VAPID key pair for Web Push. |
| `ensure_vapid_keys` | Create and store a VAPID key pair unless one is configured (runs on container start). |
| `marquee_to_csv` | Convert a Marquee export to CSV. |

### 🚀 Deployment and CI

- Image: `ghcr.io/xinput/medialore:latest`. Copy the compose files from this repo, not from upstream.
- Every push to `main` that changes code runs CI, then bumps the patch version, tags it, creates a GitHub release and builds the image (`.github/workflows/release.yml`). Images are built only for version tags.
- All workflows run on the self-hosted runner `medialore` (`runs-on: [self-hosted, linux, x64, docker]`, defined in the homelab repo under `stacks/github-runners`).
- Gunicorn runs three workers by default (`WEB_CONCURRENCY`).
- Upstream workflows removed: app tests, docs build, CodeQL and the stale-issue bot. Dependabot runs weekly.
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
