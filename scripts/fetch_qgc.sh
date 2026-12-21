#!/usr/bin/env bash
# Downloads the QGroundControl source at a pinned version and links the custom overlay.
source "$(dirname "$0")/common.sh"

mkdir -p "$EXTERNAL_DIR"
if [[ ! -d "$QGC_DIR/.git" ]]; then
    log "QGroundControl $QGC_TAG: downloading..."
    git clone --depth 1 --branch "$QGC_TAG" --recurse-submodules --shallow-submodules \
        "$QGC_REPO" "$QGC_DIR"
else
    current="$(git -C "$QGC_DIR" describe --tags --exact-match 2>/dev/null || echo '?')"
    if [[ "$current" != "$QGC_TAG" ]]; then
        log "Updating QGC $current -> $QGC_TAG..."
        git -C "$QGC_DIR" fetch --depth 1 origin tag "$QGC_TAG"
        git -C "$QGC_DIR" checkout -q "$QGC_TAG"
        git -C "$QGC_DIR" submodule update --init --recursive --depth 1
    else
        log "QGroundControl is already at $QGC_TAG"
    fi
fi

# Overlay: QGC makes a custom build when it finds a "custom/" directory in its source root.
link="$QGC_DIR/custom"
if [[ -e "$link" && ! -L "$link" ]]; then
    die "$link is a real directory; remove it by hand (our overlay lives in gcs-custom/)."
fi
ln -sfn "$CUSTOM_DIR" "$link"
log "Linked custom/ -> gcs-custom/"

# The QGC build needs a .venv with pip in the source root (MAVLink code generator).
# Without python3-venv CMake cannot create it; if uv is available prepare it here.
if [[ ! -x "$QGC_DIR/.venv/bin/python" ]] && command -v uv >/dev/null; then
    log "Preparing the QGC Python environment (.venv)"
    uv venv -q --seed "$QGC_DIR/.venv"
    UV_PYTHON="$QGC_DIR/.venv/bin/python" "$QGC_DIR/.venv/bin/python" "$QGC_DIR/tools/setup/install_python.py" scripts
fi
