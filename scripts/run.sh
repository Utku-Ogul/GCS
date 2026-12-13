#!/usr/bin/env bash
# Derlenmiş GCS'yi çalıştırır. Ek argümanlar uygulamaya geçer
# (ör. --logging:GCS.Plugin  ile eklenti loglarını açın).
source "$(dirname "$0")/common.sh"

bin="$(find "$BUILD_DIR" -maxdepth 3 -type f -name 'GCS' -perm -u+x 2>/dev/null | head -1)"
[[ -n "$bin" ]] || die "Çalıştırılabilir bulunamadı. Önce: scripts/build.sh"
export LD_LIBRARY_PATH="$QT_ROOT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$bin" "$@"
