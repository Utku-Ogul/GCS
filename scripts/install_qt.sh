#!/usr/bin/env bash
# Qt'yi aqtinstall ile $QT_INSTALL_DIR altına kurar (sudo gerekmez).
source "$(dirname "$0")/common.sh"

if [[ -x "$QT_ROOT/bin/qmake" ]]; then
    log "Qt $QT_VERSION zaten kurulu: $QT_ROOT"; exit 0
fi
[[ -d "$QGC_DIR" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"

# aqtinstall'ı sistem/kişisel Python ortamına değil, ayrı bir ortama kur
QT_VENV="$EXTERNAL_DIR/.venv-qt"
if [[ ! -x "$QT_VENV/bin/python" ]]; then
    if command -v uv >/dev/null; then uv venv -q --seed "$QT_VENV"
    else /usr/bin/python3 -m venv "$QT_VENV" || die "python3-venv yok: sudo apt install python3-venv"; fi
fi

# QGC aracı PATH'te 'aqt' bulursa kendisi kurmaya çalışmaz (sistem Python'u PEP 668 ile kilitli)
if [[ ! -x "$QT_VENV/bin/aqt" ]]; then
    if command -v uv >/dev/null; then uv pip install -q -p "$QT_VENV" aqtinstall
    else "$QT_VENV/bin/pip" install -q aqtinstall; fi
fi
export PATH="$QT_VENV/bin:$PATH"

log "Qt $QT_VERSION kuruluyor -> $QT_INSTALL_DIR  (birkaç GB indirme)"
"$QT_VENV/bin/python" "$QGC_DIR/tools/setup/install_qt.py" install \
    --version "$QT_VERSION" --host linux --target desktop --arch "$QT_ARCH" \
    --outdir "$QT_INSTALL_DIR" --modules "$QT_MODULES"
log "Qt kuruldu: $QT_ROOT"
