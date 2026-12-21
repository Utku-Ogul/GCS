#!/usr/bin/env bash
# Builds the GCS.   Usage: scripts/build.sh [--debug] [--clean]
source "$(dirname "$0")/common.sh"

for arg in "$@"; do
    case "$arg" in
        --debug) BUILD_TYPE=Debug ;;
        --clean) log "cleaning build/"; rm -rf "$BUILD_DIR" ;;
        *) die "Unknown argument: $arg" ;;
    esac
done

[[ -L "$QGC_DIR/custom" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"
[[ -x "$QT_ROOT/bin/qt-cmake" ]] || die "Qt $QT_VERSION not found ($QT_ROOT). First run: scripts/install_qt.sh"

if [[ ! -f "$BUILD_DIR/build.ninja" ]]; then
    log "Configuring CMake ($BUILD_TYPE)..."
    python3 "$QGC_DIR/tools/configure.py" -S "$QGC_DIR" -B "$BUILD_DIR" \
        -t "$BUILD_TYPE" --qt-root "$QT_ROOT"
fi

log "Building ($JOBS jobs)..."
cmake --build "$BUILD_DIR" --parallel "$JOBS"
log "Done. To run it: scripts/run.sh"
