#!/usr/bin/env bash
# Parça Yapılandırıcı web modülünü başlatır:  http://localhost:8080
# Kullanım: scripts/configurator.sh [--port 8080] [--host 0.0.0.0]
source "$(dirname "$0")/common.sh"
APP_DIR="$ROOT_DIR/configurator"
VENV="$APP_DIR/.venv"

if command -v uv >/dev/null; then
    # uv.lock'taki kesin sürümler; ortam zaten uyumluysa saniyenin altında biter
    (cd "$APP_DIR" && uv sync -q --frozen --no-default-groups --inexact) || die "Python ortamı kurulamadı (uv sync)"
elif [[ ! -x "$VENV/bin/python" ]]; then
    log "Python ortamı kuruluyor ($VENV) — uv yok, pip ile requirements.txt"
    python3 -m venv "$VENV" || die "python3-venv yok: sudo apt install python3-venv  (veya uv kurun)"
    "$VENV/bin/pip" install -q -r "$APP_DIR/requirements.txt"
fi

PORT=8080; HOST=127.0.0.1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --host) HOST="$2"; shift 2 ;;
        *) die "Bilinmeyen argüman: $1" ;;
    esac
done
log "Parça Yapılandırıcı: http://$HOST:$PORT"
cd "$APP_DIR"
exec "$VENV/bin/uvicorn" app.main:app --host "$HOST" --port "$PORT"
