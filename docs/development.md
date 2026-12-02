# Development

This page covers working on Medialore from source.

## Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- [tailwindcss CLI](https://tailwindcss.com/docs/installation/tailwind-cli) (install with `npm install -g tailwindcss @tailwindcss/cli`)
- Docker
- Redis

## General setup

### Clone the repository

```bash
git clone <this-repo-url>
cd tracker-project
```

### Start Redis

If you do not already have Redis running locally, start it with Docker:

```bash
docker run -d --name redis -p 6379:6379 --restart unless-stopped redis:8-alpine
```

### Install dependencies

uv manages the Python environment and dependencies:

```bash
uv sync
uv run pre-commit install
```

Installing the development dependencies includes pre-commit. After `uv run pre-commit install`, the hooks run automatically before each commit. You can also run the full hook set manually:

```bash
uv run pre-commit run --all-files
```

### Configure environment values

Create a `.env` file in the repository root:

```bash
TMDB_API=API_KEY
MAL_API=API_KEY
IGDB_ID=IGDB_ID
IGDB_SECRET=IGDB_SECRET
STEAM_API_KEY=STEAM_API_SECRET
BGG_API_TOKEN=BGG_API_TOKEN
SECRET=SECRET
DEBUG=True
```

See [Environment Variables](env-variables.md) for the full list of supported settings.

### Prepare the database

```bash
cd src
uv run manage.py migrate
```

### Run the app

Run the Django development server:

```bash
cd src
uv run manage.py runserver
```

Run the Celery worker with the scheduler in another terminal:

```bash
cd src
uv run celery -A config worker --beat --scheduler django --loglevel DEBUG
```

Run Tailwind in another terminal:

```bash
cd src
tailwindcss -i ./static/css/input.css -o ./static/css/tailwind.css --watch
```

Open the development server at:

```text
http://localhost:8000
```

## Documentation

Install the docs dependency group, then serve the docs from the current checkout:

```bash
uv sync --group docs
uv run zensical serve
```

## Testing

Run the test suite with pytest from the `src` directory:

```bash
cd src
uv run pytest -n auto
```

To run one app or test module, pass its path:

```bash
cd src
uv run pytest app/tests/views/test_crud.py
```

Tests never reach the internet during a normal run:

- Every test replays its third-party HTTP traffic (TMDB, TVDB, MAL, IGDB and the other providers) from a VCR cassette. The cassettes live in `cassettes/` directories next to the test modules and are committed. API keys and issued tokens are replaced by `REDACTED` when a cassette is recorded.
- Outbound network access is blocked for the whole run, so a request that is missing from a cassette fails immediately instead of reaching a live API.
- The AniBridge anime mapping file (about 9 MB) is never downloaded. Every test starts with a small subset of it cached, from `src/app/tests/mock_data/anibridge_mappings.json`.

See `src/conftest.py` for the details.

When a test makes a new or different HTTP request, record its cassette against the live APIs:

```bash
cd src
uv run pytest --record-mode=once app/tests/views/test_crud.py
```

`once` only records tests that have no cassette yet. To refresh an existing cassette, delete its file first. Commit new cassettes together with the test. If a test needs an AniBridge mapping entry that the subset does not have, add it from the [AniBridge release](https://github.com/anibridge/anibridge-mappings/releases) to the fixture file.

Two groups of tests are excluded from the default run:

- `network` tests talk to a live API on purpose, without a cassette.
- `browser` tests drive a real Chromium through Playwright.

Run them explicitly with `-m`:

```bash
cd src
uv run pytest -m network
uv run playwright install chromium
uv run pytest -m browser
```

### Cache version

Provider metadata is cached in Redis for 24 hours. When a provider adds, removes or renames a key in the metadata it returns, bump `CACHES["default"]["VERSION"]` in `src/config/settings.py`. Otherwise pages keep reading the old cached dicts, without the new key, for up to a day after the deploy.

`app/tests/providers/test_cache_version.py` enforces this. It compares the keys each provider returns with a snapshot recorded for one cache version. When the keys change, it fails until you bump the version and update `CACHE_VERSION` and `EXPECTED_KEYS` in the test.

## Continuous integration

The `CI` workflow (`.github/workflows/ci.yml`) runs on every push and pull request to `main`. It runs `ruff` on `src`, `djlint`, the missing-migrations check and the default pytest run. The `Release` workflow only starts after `CI` succeeds on `main`, so a failing commit is never tagged or published as an image.

## Releases

Every push to `main` that passes CI is released automatically: the `Release` workflow bumps the patch version in `pyproject.toml` and `uv.lock`, commits the bump, tags it, creates the GitHub release and starts the Docker image build.

Do not bump the patch version by hand. To release a new minor or major version, set it in `pyproject.toml` and `uv.lock` in your commit: when the version in `pyproject.toml` has no tag yet, the workflow releases it as it is instead of bumping again.

## Planning documents

Keep design specs and implementation plans out of `docs/`: every Markdown file there is published on the documentation site, even when it is not in the navigation. `.planning/` is gitignored for local notes.
