#!/usr/bin/env bash
# GCS'yi derler.   Kullanım: scripts/build.sh [--debug] [--clean]
source "$(dirname "$0")/common.sh"

for arg in "$@"; do
    case "$arg" in
        --debug) BUILD_TYPE=Debug ;;
        --clean) log "build/ temizleniyor"; rm -rf "$BUILD_DIR" ;;
        *) die "Bilinmeyen argüman: $arg" ;;
    esac
done

[[ -L "$QGC_DIR/custom" ]] || "$ROOT_DIR/scripts/fetch_qgc.sh"
[[ -x "$QT_ROOT/bin/qt-cmake" ]] || die "Qt $QT_VERSION bulunamadı ($QT_ROOT). Önce: scripts/install_qt.sh"

if [[ ! -f "$BUILD_DIR/build.ninja" ]]; then
    log "CMake yapılandırılıyor ($BUILD_TYPE)..."
    python3 "$QGC_DIR/tools/configure.py" -S "$QGC_DIR" -B "$BUILD_DIR" \
        -t "$BUILD_TYPE" --qt-root "$QT_ROOT"
fi

log "Derleniyor ($JOBS iş parçacığı)..."
cmake --build "$BUILD_DIR" --parallel "$JOBS"
log "Tamam. Çalıştırmak için: scripts/run.sh"
