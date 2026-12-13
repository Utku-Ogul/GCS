#!/usr/bin/env bash
# Sistem paketlerini (derleyici, GStreamer, SDL vb.) kurar. sudo ister.
source "$(dirname "$0")/common.sh"

[[ -d "$QGC_DIR" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"

log "QGC sistem bağımlılıkları kuruluyor (sudo gerekir)..."
python3 "$QGC_DIR/tools/setup/install_dependencies" --platform debian "$@"

# Seri porttan uçuş kontrolcüsüne erişim için
if ! id -nG "$USER" | grep -qw dialout; then
    log "$USER dialout grubuna ekleniyor (oturumu kapatıp açmanız gerekir)"
    sudo usermod -aG dialout "$USER"
fi
# ModemManager seri portları kapıp bağlantıyı bozar
if systemctl is-active --quiet ModemManager 2>/dev/null; then
    warn "ModemManager çalışıyor; seri bağlantıyı bozabilir. Kaldırmak için: sudo apt remove modemmanager"
fi
