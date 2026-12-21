#!/usr/bin/env bash
# Downloads the ArduPilot source, installs its prerequisites and builds SITL.
# Usage: scripts/setup_ardupilot.sh [copter|plane|rover|sub]   (default: copter)
source "$(dirname "$0")/common.sh"
VEHICLE="${1:-copter}"

if [[ ! -d "$ARDUPILOT_DIR/.git" ]]; then
    log "Downloading ArduPilot $ARDUPILOT_TAG..."
    git clone --branch "$ARDUPILOT_TAG" --recurse-submodules --shallow-submodules --depth 1 \
        "$ARDUPILOT_REPO" "$ARDUPILOT_DIR"
fi

if [[ ! -f "$ARDUPILOT_DIR/.prereqs_done" ]]; then
    log "Installing the ArduPilot prerequisites (needs sudo)..."
    ( cd "$ARDUPILOT_DIR" && Tools/environment_install/install-prereqs-ubuntu.sh -y )
    touch "$ARDUPILOT_DIR/.prereqs_done"
    warn "Open a new terminal for the new PATH settings (or: source ~/.profile)"
fi

log "Building SITL ($VEHICLE)..."
( cd "$ARDUPILOT_DIR" && ./waf configure --board sitl && ./waf "$VEHICLE" )
log "Done. To start the simulation: scripts/sitl.sh $VEHICLE"
