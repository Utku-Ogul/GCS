#!/usr/bin/env bash
# Installs Qt with aqtinstall under $QT_INSTALL_DIR (no sudo needed).
source "$(dirname "$0")/common.sh"

if [[ -x "$QT_ROOT/bin/qmake" ]]; then
    log "Qt $QT_VERSION is already installed: $QT_ROOT"; exit 0
fi
[[ -d "$QGC_DIR" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"

# Install aqtinstall into its own environment, not the system/personal Python
QT_VENV="$EXTERNAL_DIR/.venv-qt"
if [[ ! -x "$QT_VENV/bin/python" ]]; then
    if command -v uv >/dev/null; then uv venv -q --seed "$QT_VENV"
    else /usr/bin/python3 -m venv "$QT_VENV" || die "python3-venv is missing: sudo apt install python3-venv"; fi
fi

# If the QGC tool finds 'aqt' on PATH it does not try to install it (the system Python is locked by PEP 668)
if [[ ! -x "$QT_VENV/bin/aqt" ]]; then
    if command -v uv >/dev/null; then uv pip install -q -p "$QT_VENV" aqtinstall
    else "$QT_VENV/bin/pip" install -q aqtinstall; fi
fi
export PATH="$QT_VENV/bin:$PATH"

log "Installing Qt $QT_VERSION -> $QT_INSTALL_DIR  (a download of several GB)"
"$QT_VENV/bin/python" "$QGC_DIR/tools/setup/install_qt.py" install \
    --version "$QT_VERSION" --host linux --target desktop --arch "$QT_ARCH" \
    --outdir "$QT_INSTALL_DIR" --modules "$QT_MODULES"
log "Qt installed: $QT_ROOT"
