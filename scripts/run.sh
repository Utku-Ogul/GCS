#!/usr/bin/env bash
# Runs the built GCS. Extra arguments are passed to the application
# (e.g. --logging:GCS.Plugin  shows the plugin logs).
source "$(dirname "$0")/common.sh"

bin="$(find "$BUILD_DIR" -maxdepth 3 -type f -name 'GCS' -perm -u+x 2>/dev/null | head -1)"
[[ -n "$bin" ]] || die "Executable not found. First run: scripts/build.sh"
export LD_LIBRARY_PATH="$QT_ROOT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$bin" "$@"
