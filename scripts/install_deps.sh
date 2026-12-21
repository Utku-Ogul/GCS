#!/usr/bin/env bash
# Installs the system packages (compiler, GStreamer, SDL etc.). Needs sudo.
source "$(dirname "$0")/common.sh"

[[ -d "$QGC_DIR" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"

log "Installing the QGC system dependencies (needs sudo)..."
python3 "$QGC_DIR/tools/setup/install_dependencies" --platform debian "$@"

# For access to the flight controller over a serial port
if ! id -nG "$USER" | grep -qw dialout; then
    log "Adding $USER to the dialout group (log out and in again afterwards)"
    sudo usermod -aG dialout "$USER"
fi
# ModemManager grabs serial ports and breaks the link
if systemctl is-active --quiet ModemManager 2>/dev/null; then
    warn "ModemManager is running; it can break the serial link. To remove it: sudo apt remove modemmanager"
fi
