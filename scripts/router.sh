#!/usr/bin/env bash
# Gerçek araç için MAVLink yönlendirici: tek seri bağlantıyı QGC ve Parça Yapılandırıcı
# arasında paylaştırır (seri portu aynı anda yalnız bir program açabilir).
#
#   Uçuş kontrolcüsü --(USB/telemetri)--> router --> UDP 14550 (QGC)
#                                                 \-> UDP 14551 (Yapılandırıcı)
#
# Kullanım: scripts/router.sh [/dev/ttyACM0] [baud]
#   QGC'de: Uygulama Ayarları > Genel > "AutoConnect: USB" seçeneklerini KAPATIN,
#   yoksa QGC seri portu router'dan önce kapar. UDP 14550 otomatik bağlanır.
source "$(dirname "$0")/common.sh"

DEV="${1:-$(ls /dev/serial/by-id/*ArduPilot* /dev/serial/by-id/*CubeOrange* /dev/ttyACM0 2>/dev/null | head -1)}"
BAUD="${2:-115200}"
[[ -n "$DEV" && -e "$DEV" ]] || die "Seri cihaz bulunamadı. Kullanım: scripts/router.sh /dev/ttyACM0 [baud]"

MAVPROXY=""
for c in "$EXTERNAL_DIR/.venv-ardupilot/bin/mavproxy.py" "$HOME/venv-ardupilot/bin/mavproxy.py" "$(command -v mavproxy.py || true)"; do
    [[ -x "$c" ]] && { MAVPROXY="$c"; break; }
done
[[ -n "$MAVPROXY" ]] || die "mavproxy.py bulunamadı (pip install MAVProxy)"

log "$DEV @ $BAUD  ->  udp:14550 (QGC), udp:14551 (Yapılandırıcı)"
exec "$MAVPROXY" --master="$DEV" --baudrate "$BAUD" \
    --out=udp:127.0.0.1:14550 --out=udp:127.0.0.1:14551 \
    --daemon --non-interactive --state-basedir="${TMPDIR:-/tmp}"
