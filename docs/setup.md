# Setup

This page covers running Almanac with Docker.

## Docker

The Docker setup uses a built Almanac image. Copy the Compose file to your target host, adjust the environment values, and start the containers.

## Prerequisites

- Docker and Docker Compose installed.

## 1) Copy a Compose file

For the default SQLite setup, copy `docker-compose.yml` (included in this repo) to the target host.

SQLite is enough for most personal installs. It stores the database in the local `db` directory created beside the Compose file.

If you prefer PostgreSQL, copy `docker-compose.postgres.yml` instead. Keep its `./media:/almanac/db/media` volume: concert posters are stored there and are lost on every update without it.

## 2) Update the environment values

Open the Compose file and replace the example secret:

```yaml
SECRET=longstring
```

Use a long random value for `SECRET`. If you are running Almanac behind a reverse proxy, also set `URLS` to the public origin:

```yaml
URLS=https://almanac.mydomain.com
```

The URL must include the protocol (`https` or `http`) and should not include a trailing slash or application path. Multiple origins can be separated with commas.

For the full list of supported settings, see [Environment Variables](env-variables.md).

## 3) Start Almanac

For SQLite:

```bash
docker compose up -d
```

For PostgreSQL:

```bash
docker compose -f docker-compose.postgres.yml up -d
```

If your system uses the older Compose command, replace `docker compose` with `docker-compose`.

## 4) Open the app

Open Almanac at:

```text
http://localhost:8000
```

If you changed the port mapping in the Compose file, use the port you configured.

## Reverse Proxy Setup

When using a reverse proxy, `URLS` tells Almanac which public origins it should trust. This is required for CSRF protection, OAuth redirects, and webhook integrations.

Example:

```yaml
services:
  almanac:
    environment:
      - URLS=https://almanac.mydomain.com
```

If you see `403 Forbidden` behind a proxy, check that `URLS` exactly matches the public URL you use in the browser.

## Troubleshooting

Check the Almanac container logs:

```bash
docker logs -f almanac
```

Check the Redis container logs:

```bash
docker logs -f almanac-redis
```
