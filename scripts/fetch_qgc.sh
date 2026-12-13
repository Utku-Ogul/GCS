#!/usr/bin/env bash
# QGroundControl kaynağını sabit sürümde indirir ve custom overlay'i bağlar.
source "$(dirname "$0")/common.sh"

mkdir -p "$EXTERNAL_DIR"
if [[ ! -d "$QGC_DIR/.git" ]]; then
    log "QGroundControl $QGC_TAG indiriliyor..."
    git clone --depth 1 --branch "$QGC_TAG" --recurse-submodules --shallow-submodules \
        "$QGC_REPO" "$QGC_DIR"
else
    current="$(git -C "$QGC_DIR" describe --tags --exact-match 2>/dev/null || echo '?')"
    if [[ "$current" != "$QGC_TAG" ]]; then
        log "QGC $current -> $QGC_TAG güncelleniyor..."
        git -C "$QGC_DIR" fetch --depth 1 origin tag "$QGC_TAG"
        git -C "$QGC_DIR" checkout -q "$QGC_TAG"
        git -C "$QGC_DIR" submodule update --init --recursive --depth 1
    else
        log "QGroundControl zaten $QGC_TAG"
    fi
fi

# Overlay: QGC, kaynak kökünde "custom/" dizini görürse custom build yapar.
link="$QGC_DIR/custom"
if [[ -e "$link" && ! -L "$link" ]]; then
    die "$link gerçek bir dizin; elle kaldırın (bizim overlay gcs-custom/ altında)."
fi
ln -sfn "$CUSTOM_DIR" "$link"
log "custom/ -> gcs-custom/ bağlandı"

# QGC derlemesi kaynak kökünde pip içeren bir .venv ister (MAVLink kod üreteci).
# python3-venv kurulu değilse CMake bunu oluşturamaz; uv varsa burada hazırla.
if [[ ! -x "$QGC_DIR/.venv/bin/python" ]] && command -v uv >/dev/null; then
    log "QGC Python ortamı hazırlanıyor (.venv)"
    uv venv -q --seed "$QGC_DIR/.venv"
    UV_PYTHON="$QGC_DIR/.venv/bin/python" "$QGC_DIR/.venv/bin/python" "$QGC_DIR/tools/setup/install_python.py" scripts
fi
