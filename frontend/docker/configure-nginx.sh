#!/bin/sh
# Renders the nginx site config at container start (the nginx image runs /docker-entrypoint.d/*.sh in order).
# Every setting has a default that reproduces the docker compose setup, so a plain `docker compose up` is unchanged:
#   PORT=80   BACKEND_URL=http://backend:8000   NGINX_RESOLVER=<first nameserver in /etc/resolv.conf>
# On Railway: PORT is set by Railway; set BACKEND_URL=http://backend.railway.internal:8000 on the frontend service.
set -eu
TEMPLATE="${NGINX_TEMPLATE:-/etc/nginx/janwani/default.conf.template}"
OUT="${NGINX_SITE_CONF:-/etc/nginx/conf.d/default.conf}"
PORT="${PORT:-80}"
BACKEND_URL="${BACKEND_URL:-http://backend:8000}"
RESOLVER="${NGINX_RESOLVER:-$(awk '/^nameserver/ { print $2; exit }' /etc/resolv.conf 2>/dev/null || true)}"
RESOLVER="${RESOLVER:-127.0.0.11}"

case "$PORT" in '' | *[!0-9]*) echo "configure-nginx: PORT must be a number, got '$PORT'" >&2; exit 1 ;; esac
# scheme://host:port only (no path), so /api/... and /ws/... are passed through unchanged
if ! printf '%s' "$BACKEND_URL" | grep -Eq '^https?://[A-Za-z0-9._-]+(:[0-9]+)?$|^https?://\[[0-9A-Fa-f:.]+\](:[0-9]+)?$'; then
  echo "configure-nginx: BACKEND_URL must look like http://host:port, got '$BACKEND_URL'" >&2; exit 1
fi
case "$RESOLVER" in *:*) case "$RESOLVER" in \[*) ;; *) RESOLVER="[$RESOLVER]" ;; esac ;; esac  # IPv6 needs brackets

sed -e "s|__PORT__|$PORT|g" -e "s|__BACKEND_URL__|$BACKEND_URL|g" -e "s|__RESOLVER__|$RESOLVER|g" "$TEMPLATE" > "$OUT"
echo "configure-nginx: listening on $PORT, /api and /ws -> $BACKEND_URL (DNS $RESOLVER)"
