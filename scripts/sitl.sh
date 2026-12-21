#!/usr/bin/env bash
# Starts ArduPilot SITL. MAVLink goes to two UDP outputs:
#   14550 -> GCS (QGC listens automatically)
#   14551 -> Parts Configurator (scripts/configurator.sh, address: udpin:127.0.0.1:14551)
#
# Usage: scripts/sitl.sh [copter|plane|rover|sub] [extra sim_vehicle.py arguments...]
#   e.g.   scripts/sitl.sh copter --map --console
#         SITL_HOME=39.925,32.836,938,0 scripts/sitl.sh plane
source "$(dirname "$0")/common.sh"

VEHICLE="${1:-copter}"; shift || true
case "$VEHICLE" in
    copter) V=ArduCopter ;;
    plane)  V=ArduPlane ;;
    rover)  V=Rover ;;
    sub)    V=ArduSub ;;
    *) die "Invalid vehicle: $VEHICLE (copter|plane|rover|sub)" ;;
esac

[[ -x "$ARDUPILOT_DIR/Tools/autotest/sim_vehicle.py" ]] || die "ArduPilot is missing. First run: scripts/setup_ardupilot.sh $VEHICLE"

# Default home position (lat,lon,alt,heading) — Ankara
SITL_HOME="${SITL_HOME:-39.925018,32.836956,938,0}"
GCS_OUT="${GCS_OUT:-udp:127.0.0.1:14550}"
CONFIGURATOR_OUT="${CONFIGURATOR_OUT:-udp:127.0.0.1:14551}"

log "SITL: $V  home=$SITL_HOME  outputs=$GCS_OUT, $CONFIGURATOR_OUT"
cd "$ARDUPILOT_DIR"
# Use the project's own MAVProxy/pymavlink environment (other venvs on PATH may be broken)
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
