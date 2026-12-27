#!/bin/bash
set -euo pipefail
umask 077
: "${HUB_AUTH_TOKEN:?Set HUB_AUTH_TOKEN in hub/.env}"
: "${WEBDAV_PASSWORD:?Set WEBDAV_PASSWORD in hub/.env}"
python -m uvicorn app.main:app --host "${HUB_HOST:-0.0.0.0}" --port 8765 --no-access-log &
api=$!
WEBDAV_HOST="${WEBDAV_HOST:-0.0.0.0}" WEBDAV_PORT=8767 python -m app.webdav_server &
dav=$!
shutdown() {
    kill -TERM "$api" "$dav" 2>/dev/null || true
    wait "$api" || true
    wait "$dav" || true
}
trap shutdown EXIT
trap 'exit 0' TERM INT
wait -n "$api" "$dav"
exit 1
