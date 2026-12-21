#!/usr/bin/env bash
# MAVLink router for a real vehicle: shares one serial link between QGC and the Parts Configurator
# (only one program can open a serial port at a time).
#
#   Flight controller --(USB/telemetry)--> router --> UDP 14550 (QGC)
#                                                 \-> UDP 14551 (Configurator)
#
# Usage: scripts/router.sh [/dev/ttyACM0] [baud]
#   In QGC: TURN OFF the options under Application Settings > General > "AutoConnect: USB",
#   otherwise QGC takes the serial port before the router does. UDP 14550 connects automatically.
source "$(dirname "$0")/common.sh"

DEV="${1:-$(ls /dev/serial/by-id/*ArduPilot* /dev/serial/by-id/*CubeOrange* /dev/ttyACM0 2>/dev/null | head -1)}"
BAUD="${2:-115200}"
[[ -n "$DEV" && -e "$DEV" ]] || die "No serial device found. Usage: scripts/router.sh /dev/ttyACM0 [baud]"

MAVPROXY=""
for c in "$EXTERNAL_DIR/.venv-ardupilot/bin/mavproxy.py" "$HOME/venv-ardupilot/bin/mavproxy.py" "$(command -v mavproxy.py || true)"; do
    [[ -x "$c" ]] && { MAVPROXY="$c"; break; }
done
[[ -n "$MAVPROXY" ]] || die "mavproxy.py not found (pip install MAVProxy)"

log "$DEV @ $BAUD  ->  udp:14550 (QGC), udp:14551 (Configurator)"
exec "$MAVPROXY" --master="$DEV" --baudrate "$BAUD" \
    --out=udp:127.0.0.1:14550 --out=udp:127.0.0.1:14551 \
    --daemon --non-interactive --state-basedir="${TMPDIR:-/tmp}"
