#!/usr/bin/env bash
# Starts the Parts Configurator web module:  http://localhost:8080
# Usage: scripts/configurator.sh [--port 8080] [--host 0.0.0.0]
source "$(dirname "$0")/common.sh"
APP_DIR="$ROOT_DIR/configurator"
VENV="$APP_DIR/.venv"

if command -v uv >/dev/null; then
    # exact versions from uv.lock; takes under a second when the environment is already up to date
    (cd "$APP_DIR" && uv sync -q --frozen --no-default-groups --inexact) || die "Could not set up the Python environment (uv sync)"
elif [[ ! -x "$VENV/bin/python" ]]; then
    log "Setting up the Python environment ($VENV) — no uv, using pip with requirements.txt"
    python3 -m venv "$VENV" || die "python3-venv is missing: sudo apt install python3-venv  (or install uv)"
    "$VENV/bin/pip" install -q -r "$APP_DIR/requirements.txt"
fi

PORT=8080; HOST=127.0.0.1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --host) HOST="$2"; shift 2 ;;
        *) die "Unknown argument: $1" ;;
    esac
done
log "Parts Configurator: http://$HOST:$PORT"
cd "$APP_DIR"
exec "$VENV/bin/uvicorn" app.main:app --host "$HOST" --port "$PORT"
