#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="${1:-movemoive-web}"
PORT="${2:-8010}"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVICE_TEMPLATE="$WORK_DIR/deploy/systemd/movemoive-web.service"
SERVICE_TARGET="/etc/systemd/system/${SERVICE_NAME}.service"
PYTHON_BIN="$(command -v python3)"
SERVICE_USER="${SUDO_USER:-$USER}"
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"

if [[ ! -f "$SERVICE_TEMPLATE" ]]; then
  echo "service template not found: $SERVICE_TEMPLATE"
  exit 1
fi

TMP_FILE="$(mktemp)"
trap 'rm -f "$TMP_FILE"' EXIT

sed \
  -e "s|__SERVICE_USER__|$SERVICE_USER|g" \
  -e "s|__SERVICE_GROUP__|$SERVICE_GROUP|g" \
  -e "s|__WORK_DIR__|$WORK_DIR|g" \
  -e "s|__PYTHON_BIN__|$PYTHON_BIN|g" \
  -e "s|__PORT__|$PORT|g" \
  "$SERVICE_TEMPLATE" > "$TMP_FILE"

sudo cp "$TMP_FILE" "$SERVICE_TARGET"
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
sudo systemctl restart "$SERVICE_NAME"

sudo systemctl --no-pager --full status "$SERVICE_NAME" || true

echo "installed: $SERVICE_TARGET"
echo "service: $SERVICE_NAME"
echo "url: http://127.0.0.1:$PORT"
