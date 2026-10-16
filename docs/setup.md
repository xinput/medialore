# Setup

This page covers running Medialore with Docker.

## Docker

The Docker setup uses a built Medialore image. Copy the Compose file to your target host, adjust the environment values, and start the containers.

## Prerequisites

- Docker and Docker Compose installed.

## 1) Copy a Compose file

For the default SQLite setup, copy `docker-compose.yml` (included in this repo) to the target host.

SQLite is enough for most personal installs. It stores the database in the local `db` directory created beside the Compose file.

If you prefer PostgreSQL, copy `docker-compose.postgres.yml` instead. Keep its `./media:/almanac/db/media` volume: concert posters are stored there and are lost on every update without it.

## 2) Update the environment values

Create a `.env` file next to the Compose file with a long random secret. Compose refuses to start without it:

```bash
echo "SECRET=$(openssl rand -hex 32)" > .env
```

Medialore also refuses to start with the old example value `longstring`. Changing `SECRET` logs everyone out, and Trakt has to be connected again. If you are running Medialore behind a reverse proxy, also set `URLS` to the public origin:

```yaml
URLS=https://medialore.mydomain.com
```

The URL must include the protocol (`https` or `http`) and should not include a trailing slash or application path. Multiple origins can be separated with commas.

For the full list of supported settings, see [Environment Variables](env-variables.md).

## 3) Start Medialore

For SQLite:

```bash
docker compose up -d
```

For PostgreSQL:

```bash
docker compose -f docker-compose.postgres.yml up -d
```

If your system uses the older Compose command, replace `docker compose` with `docker-compose`.

### Upgrading from Almanac 1.x

Medialore 2.0 renames the compose service and containers from `almanac` to `medialore`. Data paths (`/almanac/db`) and the PostgreSQL names stay the same, so your data is kept. If you use the compose file from this repo, start it once with:

```bash
docker compose up -d --remove-orphans
```

This removes the old `almanac` container, which would otherwise keep port 8000. If you only change `image:` in your own compose file to `ghcr.io/xinput/medialore:latest`, a normal `docker compose pull && docker compose up -d` is enough.

## 4) Open the app

Open Medialore at:

```text
http://localhost:8000
```

If you changed the port mapping in the Compose file, use the port you configured.

## Reverse Proxy Setup

When using a reverse proxy, `URLS` tells Medialore which public origins it should trust. This is required for CSRF protection, OAuth redirects, and webhook integrations.

Example:

```yaml
services:
  medialore:
    environment:
      - URLS=https://medialore.mydomain.com
```

If you see `403 Forbidden` behind a proxy, check that `URLS` exactly matches the public URL you use in the browser.

## Troubleshooting

Check the Medialore container logs:

```bash
docker logs -f medialore
```

Check the Redis container logs:

```bash
docker logs -f medialore-redis
```
