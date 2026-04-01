#!/usr/bin/env bash
set -euo pipefail

SITE_NAME="${1:-movemoive}"
SERVICE_PORT="${2:-8010}"
MEDIAHANDLE_PORT="${3:-8000}"
SERVICE_PREFIX="${4:-/xmindvideo}"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TEMPLATE_PATH="$WORK_DIR/deploy/nginx/service-proxy.conf"
SITE_PATH="/etc/nginx/sites-available/${SITE_NAME}"
ENABLED_PATH="/etc/nginx/sites-enabled/${SITE_NAME}"

SERVICE_PREFIX="/${SERVICE_PREFIX#/}"
if [[ "$SERVICE_PREFIX" != "/" ]]; then
  SERVICE_PREFIX="${SERVICE_PREFIX%/}"
fi

if [[ "$SERVICE_PREFIX" == "/" ]]; then
  echo "invalid prefix: /"
  exit 1
fi

if [[ ! -f "$TEMPLATE_PATH" ]]; then
  echo "nginx template not found: $TEMPLATE_PATH"
  exit 1
fi

if ! command -v nginx >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y nginx
fi

TMP_FILE="$(mktemp)"
trap 'rm -f "$TMP_FILE"' EXIT

sed \
  -e "s|__SERVICE_PORT__|${SERVICE_PORT}|g" \
  -e "s|__MEDIAHANDLE_PORT__|${MEDIAHANDLE_PORT}|g" \
  -e "s|__SERVICE_PREFIX__|${SERVICE_PREFIX}|g" \
  "$TEMPLATE_PATH" > "$TMP_FILE"

sudo cp "$TMP_FILE" "$SITE_PATH"

if [[ -L /etc/nginx/sites-enabled/default || -f /etc/nginx/sites-enabled/default ]]; then
  sudo rm -f /etc/nginx/sites-enabled/default
fi

if [[ -f /etc/nginx/conf.d/mediahandle.conf ]]; then
  sudo mv /etc/nginx/conf.d/mediahandle.conf /etc/nginx/conf.d/mediahandle.conf.bak
  echo "disabled conflicting vhost: /etc/nginx/conf.d/mediahandle.conf -> .bak"
fi

sudo ln -sfn "$SITE_PATH" "$ENABLED_PATH"

sudo nginx -t
sudo systemctl enable nginx
sudo systemctl restart nginx

sudo systemctl --no-pager --full status nginx || true

echo "installed: $SITE_PATH"
echo "enabled: $ENABLED_PATH"
echo "legacy route: / -> 127.0.0.1:${MEDIAHANDLE_PORT}"
echo "service route: ${SERVICE_PREFIX}/ -> 127.0.0.1:${SERVICE_PORT}"
