#!/usr/bin/env bash
# ArduPilot SITL'i başlatır. MAVLink iki UDP çıkışa verilir:
#   14550 -> GCS (QGC otomatik dinler)
#   14551 -> Parça Yapılandırıcı (scripts/configurator.sh, adres: udpin:0.0.0.0:14551)
#
# Kullanım: scripts/sitl.sh [copter|plane|rover|sub] [sim_vehicle.py ek argümanları...]
#   ör.   scripts/sitl.sh copter --map --console
#         SITL_HOME=39.925,32.836,938,0 scripts/sitl.sh plane
source "$(dirname "$0")/common.sh"

VEHICLE="${1:-copter}"; shift || true
case "$VEHICLE" in
    copter) V=ArduCopter ;;
    plane)  V=ArduPlane ;;
    rover)  V=Rover ;;
    sub)    V=ArduSub ;;
    *) die "Geçersiz araç: $VEHICLE (copter|plane|rover|sub)" ;;
esac

[[ -x "$ARDUPILOT_DIR/Tools/autotest/sim_vehicle.py" ]] || die "ArduPilot yok. Önce: scripts/setup_ardupilot.sh $VEHICLE"

# Varsayılan ev konumu (lat,lon,alt,heading) — Ankara
SITL_HOME="${SITL_HOME:-39.925018,32.836956,938,0}"
GCS_OUT="${GCS_OUT:-udp:127.0.0.1:14550}"
CONFIGURATOR_OUT="${CONFIGURATOR_OUT:-udp:127.0.0.1:14551}"

log "SITL: $V  home=$SITL_HOME  çıkış=$GCS_OUT, $CONFIGURATOR_OUT"
cd "$ARDUPILOT_DIR"
# Projenin kendi MAVProxy/pymavlink ortamını kullan (PATH'teki başka venv'ler bozuk olabilir)
for venv in "$EXTERNAL_DIR/.venv-ardupilot" "$HOME/venv-ardupilot"; do
    if [[ -x "$venv/bin/mavproxy.py" ]] && "$venv/bin/python3" -c "import pymavlink" 2>/dev/null; then
        export PATH="$venv/bin:$PATH"; break
    fi
done
exec python3 Tools/autotest/sim_vehicle.py -v "$V" \
    --custom-location="$SITL_HOME" \
    --out="$GCS_OUT" \
    --out="$CONFIGURATOR_OUT" \
    --no-rebuild \
    "$@"
