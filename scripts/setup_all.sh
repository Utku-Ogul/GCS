#!/usr/bin/env bash
# Sıfırdan tam kurulum: QGC kaynağı -> sistem paketleri -> Qt -> derleme
source "$(dirname "$0")/common.sh"
"$ROOT_DIR/scripts/fetch_qgc.sh"
"$ROOT_DIR/scripts/install_deps.sh"
"$ROOT_DIR/scripts/install_qt.sh"
"$ROOT_DIR/scripts/build.sh"
log "Kurulum bitti. SITL için: scripts/setup_ardupilot.sh && scripts/sitl.sh"
