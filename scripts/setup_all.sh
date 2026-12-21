#!/usr/bin/env bash
# Full setup from scratch: QGC source -> system packages -> Qt -> build
source "$(dirname "$0")/common.sh"
"$ROOT_DIR/scripts/fetch_qgc.sh"
"$ROOT_DIR/scripts/install_deps.sh"
"$ROOT_DIR/scripts/install_qt.sh"
"$ROOT_DIR/scripts/build.sh"
log "Setup finished. For SITL: scripts/setup_ardupilot.sh && scripts/sitl.sh"
