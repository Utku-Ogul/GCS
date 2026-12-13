#!/usr/bin/env bash
# ArduPilot kaynağını indirir, ön gereksinimleri kurar ve SITL'i derler.
# Kullanım: scripts/setup_ardupilot.sh [copter|plane|rover|sub]   (varsayılan: copter)
source "$(dirname "$0")/common.sh"
VEHICLE="${1:-copter}"

if [[ ! -d "$ARDUPILOT_DIR/.git" ]]; then
    log "ArduPilot $ARDUPILOT_TAG indiriliyor..."
    git clone --branch "$ARDUPILOT_TAG" --recurse-submodules --shallow-submodules --depth 1 \
        "$ARDUPILOT_REPO" "$ARDUPILOT_DIR"
fi

if [[ ! -f "$ARDUPILOT_DIR/.prereqs_done" ]]; then
    log "ArduPilot ön gereksinimleri kuruluyor (sudo gerekir)..."
    ( cd "$ARDUPILOT_DIR" && Tools/environment_install/install-prereqs-ubuntu.sh -y )
    touch "$ARDUPILOT_DIR/.prereqs_done"
    warn "Yeni PATH ayarları için terminali yeniden açın (veya: source ~/.profile)"
fi

log "SITL derleniyor ($VEHICLE)..."
( cd "$ARDUPILOT_DIR" && ./waf configure --board sitl && ./waf "$VEHICLE" )
log "Tamam. Simülasyonu başlatmak için: scripts/sitl.sh $VEHICLE"
