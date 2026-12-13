"""GCS güvenlik katmanı: operatör hatalarına ve web saldırılarına karşı sunucu tarafı kurallar.

Kaynak: tests/safety/*.yaml (kodu görmeyen ajanların yazdığı senaryolar). Her kural bir senaryo id'sine bağlıdır.
"""
from __future__ import annotations

import ipaddress
import math
import os
import threading
import time

# ----------------------------------------------------------------- operatör varlığı (host_client: *_heartbeat_*)
PRESENCE_TIMEOUT_S = float(os.environ.get("GCS_PRESENCE_TIMEOUT", "3"))


class Presence:
    """Bir tarayıcı en son ne zaman durum sorguladı? Kimse izlemiyorsa GCS heartbeat'i kesilir ki
    araçtaki GCS failsafe'i (FS_GCS_ENABLE) çalışabilsin. Zaman ölçümü monotonik saatle."""

    def __init__(self) -> None:
        self._last = None
        self._lock = threading.Lock()

    def seen(self) -> None:
        with self._lock:
            self._last = time.monotonic()

    def age(self) -> float | None:
        with self._lock:
            return None if self._last is None else time.monotonic() - self._last

    def active(self) -> bool:
        a = self.age()
        return a is not None and a <= PRESENCE_TIMEOUT_S


PRESENCE = Presence()


class SafetyError(Exception):
    """Komut güvenlik kuralı yüzünden reddedildi (HTTP 409 / 422)."""

    def __init__(self, msg: str, code: int = 409, need_confirm: bool = False):
        super().__init__(msg)
        self.code = code
        self.need_confirm = need_confirm


# ----------------------------------------------------------------- komut kuralları
CMD_REBOOT = 246
CMD_ARM = 400
CMD_SET_HOME = 179
CMD_DO_SET_MODE = 176
CALIBRATION_CMDS = {241: "ön uçuş kalibrasyonu", 42424: "pusula kalibrasyonu", 42425: "pusula kalibrasyon kabulü",
                    42426: "pusula kalibrasyon iptali", 42429: "ivmeölçer konum onayı", 242: "ön uçuş depolama",
                    245: "ön uçuş UAVCAN"}
FORCE_REBOOT_MAGIC = 20190226
FORCE_DISARM_MAGIC = 21196
SAFE_MODES = {"RTL", "LAND", "BRAKE", "SMART_RTL", "LOITER", "ALT_HOLD", "POSHOLD"}   # bayat görüntüde bile izinli

# Uçuşta değiştirilmesi motor çıkışlarını / gövdeyi değiştiren parametreler
ARMED_FORBIDDEN_PARAMS = ("FRAME_", "MOT_PWM_TYPE", "SERVO_DSHOT", "SERVO_BLH", "CAN_", "BRD_", "SERIAL",
                          "INS_ACC", "INS_GYR", "AHRS_ORIENT", "COMPASS_ORIENT", "SCR_")


def _armed_param_blocked(name: str) -> bool:
    if name.startswith("SERVO") and name.endswith("_FUNCTION"):
        return True
    return name.startswith(ARMED_FORBIDDEN_PARAMS)


# Genel komut ucundan (/api/flight/command) yalnız bu komutlar geçer (izin listesi). Arm/kalkış/goto/mod/acil durdurma
# kendi korumalı uçlarından yapılır; uçuş sonlandırma (185), paraşüt (208), motor testi (209), reposition (192),
# parametre sıfırlama (245 dahil depolama) gibi komutlar bu yoldan asla gönderilemez.
ALLOWED_COMMANDS = {
    178: "hız değiştir", 179: "ev konumu", 181: "röle", 183: "servo çıkışı", 195: "ROI konumu", 197: "ROI sıfırla",
    203: "kamera tetik", 205: "gimbal", 2000: "fotoğraf başlat", 2001: "fotoğraf durdur", 2500: "video başlat",
    2501: "video durdur", 241: "ön uçuş kalibrasyonu", 42424: "pusula kalibrasyonu",
    42425: "pusula kalibrasyon kabulü", 42426: "pusula kalibrasyon iptali", 42429: "ivmeölçer konum onayı",
    246: "yeniden başlatma", 511: "mesaj aralığı", 512: "mesaj isteği", 520: "otopilot yetenekleri",
}
# ArduPilot SERVOn_FUNCTION motor çıkışları: Motor1-8 = 33-40, Motor9-12 = 82-85
MOTOR_FUNCTIONS = set(range(33, 41)) | set(range(82, 86))


def check_command(cmd: int, params: list[float], armed: bool, servo_function: float | None = None) -> None:
    p = list(params) + [0.0] * (7 - len(params))
    if cmd not in ALLOWED_COMMANDS:
        raise SafetyError(f"MAV_CMD {cmd} genel komut ucundan gönderilemez (izin listesinde yok) — "
                          "arm/kalkış/goto/mod/acil durdurma için kendi düğmelerini kullanın", 403)
    if cmd == 183 and servo_function is not None and int(servo_function) in MOTOR_FUNCTIONS:
        raise SafetyError(f"SERVO{int(p[0])} bir motor çıkışı (fonksiyon {int(servo_function)}) — servo komutuyla sürülemez", 403)
    for v in p:
        if not math.isfinite(v):
            raise SafetyError("Komut parametresi sayı olmalı (NaN/Inf reddedildi)", 422)
    if cmd in CALIBRATION_CMDS and armed:
        raise SafetyError(f"Araç ARM durumda: {CALIBRATION_CMDS[cmd]} engellendi — önce DISARM edin")
    if cmd == CMD_REBOOT:
        if armed:
            raise SafetyError("Araç ARM durumda: yeniden başlatma engellendi")
        if FORCE_REBOOT_MAGIC in (int(p[0]) if p[0] == int(p[0]) else None, int(p[1]) if p[1] == int(p[1]) else None):
            raise SafetyError("Zorlamalı yeniden başlatma (20190226) normal arayüzden gönderilemez", 403)
    if cmd == CMD_ARM:
        if int(p[1]) == FORCE_DISARM_MAGIC:
            raise SafetyError("Zorlamalı disarm yalnız acil durdurma uç noktasıyla (/api/flight/emergency-stop) yapılabilir", 403)
        if int(p[0]) == 0 and armed:
            raise SafetyError("DISARM için /api/flight/arm kullanın (uçuşta disarm ek onay ister)")
    if cmd == CMD_DO_SET_MODE:
        raise SafetyError("Mod değişimi için /api/flight/mode kullanın", 422)


def check_param_write(name: str, value: float, armed: bool, meta: dict | None, confirm: bool, have_all: bool) -> None:
    if not math.isfinite(value):
        raise SafetyError(f"{name}: değer sayı olmalı", 422)
    if not have_all:
        raise SafetyError("Parametre listesi henüz tamamlanmadı — yazma, tam liste gelince açılır")
    if armed and _armed_param_blocked(name):
        raise SafetyError(f"{name}: gövde/motor çıkışı/sensör yönü parametresi uçuşta (ARM) değiştirilemez")
    if armed and not confirm:
        raise SafetyError(f"Araç ARM durumda: {name} yazmak için onay gerekir", need_confirm=True)
    rng = (meta or {}).get("r")
    if rng and not confirm:
        try:
            # metaveride aralık liste ([lo, hi]) ya da "lo..hi"/"lo hi" metni olabilir
            parts = list(rng) if isinstance(rng, (list, tuple)) else str(rng).replace("..", " ").split()
            lo, hi = (float(x) for x in parts[:2])
        except (ValueError, TypeError):
            return
        if not lo <= value <= hi:
            raise SafetyError(f"{name}={value:g} belgelenen aralığın ({lo:g}..{hi:g}) dışında — onaylayın", need_confirm=True)


# ----------------------------------------------------------------- görev doğrulama (gcs: mission_invalid_coordinates ...)
MAX_MISSION_ITEMS = 700
MAX_WP_DIST_M = float(os.environ.get("GCS_MAX_WP_DIST", "5000"))
MAX_ALT_M = 500.0
NAV_WITHOUT_POS = {20, 22, 177, 178, 179, 181, 182, 183, 184, 201, 197, 203, 206, 205, 211, 215, 112, 114, 115, 93, 92, 94, 19, 82, 31}


# ----------------------------------------------------------------- geofence / rally doğrulama
FENCE_RETURN, FENCE_POLY_IN, FENCE_POLY_OUT, FENCE_CIRCLE_IN, FENCE_CIRCLE_OUT = 5000, 5001, 5002, 5003, 5004
RALLY_POINT = 5100
MAX_FENCE_ITEMS = 200
MAX_RALLY_ITEMS = 50


def _latlon(i: int, it: dict, what: str) -> tuple[float, float]:
    try:
        lat, lon = float(it.get("lat")), float(it.get("lon"))
    except (TypeError, ValueError):
        raise SafetyError(f"{what} {i}: sayısal olmayan koordinat", 422) from None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise SafetyError(f"{what} {i}: geçersiz koordinat", 422)
    if abs(lat) < 1e-7 and abs(lon) < 1e-7:
        raise SafetyError(f"{what} {i}: 0,0 koordinatı — konum girilmemiş", 422)
    return lat, lon


def check_fence(items: list[dict], home: dict | None) -> list[str]:
    """Geofence öğeleri (MAVLink FENCE görev türü). Çokgen köşeleri ardışık gelir, her köşenin p1'i köşe sayısıdır."""
    if len(items) > MAX_FENCE_ITEMS:
        raise SafetyError(f"Geofence çok büyük ({len(items)} > {MAX_FENCE_ITEMS} öğe)", 422)
    warn: list[str] = []
    i, returns, inclusions = 0, 0, 0
    while i < len(items):
        it = items[i]
        try:
            cmd = int(it.get("command"))
        except (TypeError, ValueError):
            raise SafetyError(f"Fence {i + 1}: komut sayı olmalı", 422) from None
        lat, lon = _latlon(i + 1, it, "Fence")
        if cmd in (FENCE_POLY_IN, FENCE_POLY_OUT):
            n = int(float(it.get("p1", 0) or 0))
            if n < 3:
                raise SafetyError(f"Fence {i + 1}: çokgen en az 3 köşe olmalı (p1={n})", 422)
            group = items[i:i + n]
            if len(group) < n or any(int(g.get("command", -1)) != cmd or int(float(g.get("p1", 0) or 0)) != n for g in group):
                raise SafetyError(f"Fence {i + 1}: çokgen köşeleri ardışık ve aynı köşe sayısıyla gelmeli", 422)
            for k, g in enumerate(group):
                _latlon(i + k + 1, g, "Fence")
            if cmd == FENCE_POLY_IN:
                inclusions += 1
                if home and home.get("lat") is not None and not point_in_polygon(home["lat"], home["lon"],
                                                                                   [(float(g["lat"]), float(g["lon"])) for g in group]):
                    warn.append(f"Fence {i + 1}: ev konumu izin verilen çokgenin DIŞINDA — araç ARM olamaz / hemen fence tetiklenir")
            i += n
            continue
        if cmd in (FENCE_CIRCLE_IN, FENCE_CIRCLE_OUT):
            r = float(it.get("p1", 0) or 0)
            if not (math.isfinite(r) and 1 <= r <= 100_000):
                raise SafetyError(f"Fence {i + 1}: daire yarıçapı 1–100000 m olmalı ({r})", 422)
            if cmd == FENCE_CIRCLE_IN:
                inclusions += 1
                if home and home.get("lat") is not None and distance_m(home["lat"], home["lon"], lat, lon) > r:
                    warn.append(f"Fence {i + 1}: ev konumu izin verilen dairenin DIŞINDA")
        elif cmd == FENCE_RETURN:
            returns += 1
            if returns > 1:
                raise SafetyError("Geofence'te en fazla bir dönüş noktası olabilir", 422)
        else:
            raise SafetyError(f"Fence {i + 1}: geofence komutu değil ({cmd})", 422)
        i += 1
    return warn


def check_rally(items: list[dict], home: dict | None) -> list[str]:
    if len(items) > MAX_RALLY_ITEMS:
        raise SafetyError(f"Çok fazla rally noktası ({len(items)} > {MAX_RALLY_ITEMS})", 422)
    warn = []
    for i, it in enumerate(items, start=1):
        if int(it.get("command", RALLY_POINT)) != RALLY_POINT:
            raise SafetyError(f"Rally {i}: rally noktası komutu değil", 422)
        lat, lon = _latlon(i, it, "Rally")
        alt = float(it.get("alt", 0) or 0)
        if not (math.isfinite(alt) and 0 < alt <= MAX_ALT_M):
            raise SafetyError(f"Rally {i}: irtifa 0–{MAX_ALT_M:g} m arasında olmalı ({alt})", 422)
        if home and home.get("lat") is not None and distance_m(home["lat"], home["lon"], lat, lon) > MAX_WP_DIST_M:
            warn.append(f"Rally {i}: evden {MAX_WP_DIST_M / 1000:g} km'den uzak")
    return warn


def point_in_polygon(lat: float, lon: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    for k in range(len(poly)):
        (y1, x1), (y2, x2) = poly[k], poly[(k + 1) % len(poly)]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def distance_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def check_mission(items: list[dict], home: dict | None, confirm: bool = False,
                  alt_limit: float | None = None, nav_without_pos: set[int] | None = None,
                  terrain_ok: bool = True) -> list[str]:
    """Hatalıysa SafetyError; dönen liste onaylanmış uyarılardır."""
    nopos = nav_without_pos if nav_without_pos is not None else NAV_WITHOUT_POS
    if not items:
        raise SafetyError("Görev boş — boş görev araçtaki görevi silerdi; silmek için 'Araçtaki görevi sil' kullanın", 422)
    if len(items) > MAX_MISSION_ITEMS:
        raise SafetyError(f"Görev çok uzun ({len(items)} > {MAX_MISSION_ITEMS} öğe)", 422)
    warn = []
    limit = alt_limit or MAX_ALT_M
    for i, it in enumerate(items, start=1):
        try:
            cmd = int(it.get("command", 16))
            lat, lon, alt = float(it.get("lat", 0)), float(it.get("lon", 0)), float(it.get("alt", 0))
            frame = int(it.get("frame", 3))
        except (TypeError, ValueError):
            raise SafetyError(f"{i}. öğe: sayısal olmayan alan", 422) from None
        if not all(math.isfinite(v) for v in (lat, lon, alt)):
            raise SafetyError(f"{i}. öğe: NaN/Inf koordinat", 422)
        for k in ("p1", "p2", "p3", "p4"):
            if not math.isfinite(float(it.get(k, 0) or 0)):
                raise SafetyError(f"{i}. öğe: {k} sayı olmalı", 422)
        if cmd in nopos:
            continue
        if cmd == 22 and abs(lat) < 1e-7 and abs(lon) < 1e-7:
            continue          # TAKEOFF 0,0 = aracın bulunduğu yerden dik kalkış (ArduPilot)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise SafetyError(f"{i}. öğe: koordinat aralık dışında ({lat}, {lon})", 422)
        if abs(lat) < 1e-7 and abs(lon) < 1e-7:
            raise SafetyError(f"{i}. öğe: 0,0 koordinatı (Gine Körfezi) — konum girilmemiş", 422)
        if frame == 10 and not terrain_ok:
            raise SafetyError(f"{i}. öğe arazi (terrain) irtifalı ama araçta arazi verisi (TERRAIN_ENABLE) ve "
                              "mesafe sensörü yok — araç bu noktada görevi sürdüremez; Göreli irtifa kullanın", 422)
        if frame in (3, 10) and alt < 0:
            raise SafetyError(f"{i}. öğe: göreli irtifa negatif ({alt} m)", 422)
        if frame in (3, 10) and alt > limit:
            (warn.append if confirm else _raise)(f"{i}. öğe: irtifa {alt:g} m sınırın ({limit:g} m) üstünde")
        if home and home.get("lat") is not None:
            d = distance_m(home["lat"], home["lon"], lat, lon)
            if d > MAX_WP_DIST_M:
                (warn.append if confirm else _raise)(f"{i}. öğe evden {d / 1000:.1f} km uzakta (sınır {MAX_WP_DIST_M / 1000:g} km)")
    return warn


def _raise(msg: str):
    raise SafetyError(msg + " — bilerek istiyorsanız onaylayın", need_confirm=True)


def check_takeoff_alt(alt: float, limit: float | None, confirm: bool) -> None:
    if not math.isfinite(alt) or alt < 1:
        raise SafetyError("Kalkış irtifası en az 1 m olmalı", 422)
    if alt > (limit or 120) and not confirm:
        raise SafetyError(f"Kalkış irtifası {alt:g} m, sınır {limit or 120:g} m — onaylayın", need_confirm=True)


GOTO_CONFIRM_M = float(os.environ.get("GCS_GOTO_CONFIRM_M", "1000"))
HOME_CONFIRM_M = 500.0


def check_far(kind: str, cur: tuple[float, float] | None, target: tuple[float, float], confirm: bool) -> None:
    lat, lon = target
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise SafetyError("Koordinat geçersiz", 422)
    if abs(lat) < 1e-7 and abs(lon) < 1e-7:
        raise SafetyError("0,0 koordinatı reddedildi", 422)
    if cur is None or confirm:
        return
    d = distance_m(cur[0], cur[1], lat, lon)
    limit = GOTO_CONFIRM_M if kind == "goto" else HOME_CONFIRM_M
    if d > limit:
        raise SafetyError(f"Hedef araçtan {d:.0f} m uzakta (onaysız sınır {limit:.0f} m) — onaylayın", need_confirm=True)


# ----------------------------------------------------------------- bayat görüntü (host_client: hidden_tab_stale_telemetry_command)
STALE_VIEW_MS = 2500


def check_view(seen_mode: str | None, seen_age_ms: str | None, actual_mode: str | None, target_mode: str | None = None) -> None:
    """Operatör eski bir görüntüye bakarak komut veriyorsa reddet. Güvenli modlara geçiş her zaman serbest."""
    if target_mode in SAFE_MODES:
        return
    if seen_age_ms is None or seen_mode is None:
        raise SafetyError("Komut, operatörün güncel ekranı olmadan gönderildi (X-GCS-Seen-* yok) — "
                          "uçuş ekranından tekrar deneyin")
    if seen_age_ms is not None:
        try:
            age = float(seen_age_ms)
        except ValueError:
            age = math.inf
        if age > STALE_VIEW_MS:
            raise SafetyError(f"Ekrandaki telemetri {age / 1000:.1f} sn eski — görüntü tazelenince tekrar deneyin")
    if seen_mode and actual_mode and seen_mode != actual_mode:
        raise SafetyError(f"Araç modu değişmiş ({seen_mode} → {actual_mode}) — durumu kontrol edip tekrar deneyin")


# ----------------------------------------------------------------- web güvenliği (gcs: csrf / dns rebinding / lan)
MAX_BODY_BYTES = 2 * 1024 * 1024
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}
CSRF_HEADER = "x-gcs-request"


def _host_only(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def allowed_hosts() -> set[str]:
    extra = {h.strip().lower() for h in os.environ.get("GCS_ALLOWED_HOSTS", "").split(",") if h.strip()}
    return LOOPBACK_HOSTS | extra | {"testserver"}


def is_loopback(addr: str | None) -> bool:
    if not addr:
        return False
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return addr in ("localhost", "testclient")


def check_request(method: str, path: str, headers: dict, client_ip: str | None) -> tuple[int, str] | None:
    """None = izin; aksi halde (http kodu, açıklama)."""
    host = _host_only(headers.get("host", ""))
    if host not in allowed_hosts():
        return 421, f"Host '{host}' izinli değil (DNS rebinding koruması; GCS_ALLOWED_HOSTS ile ekleyin)"
    token = os.environ.get("GCS_TOKEN")
    if not is_loopback(client_ip):
        if not token:
            return 403, "Ağdan erişim kapalı: GCS_TOKEN tanımlayın"
        if headers.get("x-gcs-token") != token and headers.get("authorization") != f"Bearer {token}":
            return 401, "Yetkisiz: X-GCS-Token gerekli"
    if method in ("POST", "PUT", "DELETE", "PATCH") and path.startswith("/api/"):
        origin = headers.get("origin")
        if origin and _host_only(origin.split("://", 1)[-1]) not in allowed_hosts():
            return 403, f"Origin '{origin}' izinli değil (CSRF koruması)"
        if headers.get(CSRF_HEADER) != "1":
            return 403, "Eksik X-GCS-Request başlığı (CSRF koruması)"
    return None


CSP = ("default-src 'self'; script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
       "style-src 'self' 'unsafe-inline' https://unpkg.com; img-src 'self' data: blob: https: http:; "
       "media-src 'self' blob: https: http:; connect-src 'self' https: http:; frame-src https: http:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
