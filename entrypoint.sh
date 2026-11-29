#!/bin/sh

set -e

python manage.py migrate --noinput
python manage.py ensure_vapid_keys
python manage.py refresh_netflix_top10 --if-empty || true

PUID=${PUID:-1000}
PGID=${PGID:-1000}

groupmod -o -g "$PGID" abc
usermod -o -u "$PUID" abc

chown abc:abc /almanac
chown -R abc:abc db
chown -R abc:abc staticfiles
chown -R abc:abc /var/log/nginx
chown -R abc:abc /var/lib/nginx

exec supervisord -c /etc/supervisord.conf