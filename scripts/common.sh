#!/usr/bin/env bash
# Tüm scriptlerin ortak değişkenleri
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../config/versions.env
source "$ROOT_DIR/config/versions.env"
[[ -f "$ROOT_DIR/config/local.env" ]] && source "$ROOT_DIR/config/local.env"   # kişisel override (git'e girmez)

EXTERNAL_DIR="$ROOT_DIR/external"
QGC_DIR="$EXTERNAL_DIR/qgroundcontrol"
ARDUPILOT_DIR="$EXTERNAL_DIR/ardupilot"
CUSTOM_DIR="$ROOT_DIR/gcs-custom"
BUILD_DIR="$ROOT_DIR/build"
QT_ROOT="$QT_INSTALL_DIR/$QT_VERSION/gcc_64"
JOBS="${JOBS:-$(nproc)}"

log()  { printf '\033[1;34m[gcs]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[gcs]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[gcs]\033[0m %s\n' "$*" >&2; exit 1; }
