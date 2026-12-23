"""GCS safety layer: server-side rules against operator mistakes and web attacks.

Source: tests/safety/*.yaml (scenarios written by agents that never saw the code). Every rule maps to a scenario id.
"""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import math
import os
import threading
import time

from fastapi.responses import JSONResponse

from .i18n import N_, _

# ----------------------------------------------------------------- operator presence (host_client: *_heartbeat_*)
PRESENCE_TIMEOUT_S = float(os.environ.get("GCS_PRESENCE_TIMEOUT", "3"))


class Presence:
    """When did a browser last ask for the status? If nobody is watching, the GCS heartbeat stops so that
    the GCS failsafe on the vehicle (FS_GCS_ENABLE) can act. Time is measured with the monotonic clock."""

    def __init__(self) -> None:
        self._last = None
        self._flown = False            # this vehicle has been watched on the flight screen
        self._lock = threading.Lock()

    def seen(self, flight: bool = True, armed: bool = False) -> None:
        """flight: the flight screen asked. The Parts Configurator counts as well, but not for a vehicle in flight whose flight screen
        was closed: its tab in the background would keep the failsafe quiet although nobody can fly the vehicle any more."""
        with self._lock:
            if flight or not (armed and self._flown):
                self._last = time.monotonic()
            self._flown |= flight

    def new_vehicle(self) -> None:
        with self._lock:
            self._flown = False

    def age(self) -> float | None:
        with self._lock:
            return None if self._last is None else time.monotonic() - self._last

    def active(self) -> bool:
        a = self.age()
        return a is not None and a <= PRESENCE_TIMEOUT_S


PRESENCE = Presence()


class SafetyError(Exception):
    """The command was rejected by a safety rule (HTTP 409 / 422)."""

    def __init__(self, msg: str, code: int = 409, need_confirm: bool = False):
        super().__init__(msg)
        self.code = code
        self.need_confirm = need_confirm


def finite(x):
    """The value for JSON: NaN and infinity, which it cannot express, become null."""
    if isinstance(x, dict):
        return {k: finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [finite(v) for v in x]
    return None if isinstance(x, float) and not math.isfinite(x) else x


class SafeJSON(JSONResponse):
    """One odd number from the vehicle must not turn a whole answer (the flight screen, the jobs) into an error."""

    def render(self, content) -> bytes:
        try:
            return super().render(content)
        except ValueError:                     # also a half character (UnicodeEncodeError), which goes out as \\udxxx
            return json.dumps(finite(content)).encode()


# ----------------------------------------------------------------- command rules
CMD_REBOOT = 246
CMD_ARM = 400
CMD_SET_HOME = 179
CMD_DO_SET_MODE = 176
CALIBRATION_CMDS = {241: N_("pre-flight calibration"), 42424: N_("compass calibration"), 42425: N_("compass calibration accept"),
                    42426: N_("compass calibration cancel"), 42429: N_("accelerometer position confirmation"), 242: N_("pre-flight storage"),
                    245: N_("pre-flight UAVCAN")}
FORCE_REBOOT_MAGIC = 20190226
FORCE_DISARM_MAGIC = 21196
SAFE_MODES = {"RTL", "LAND", "BRAKE", "SMART_RTL", "LOITER", "ALT_HOLD", "POSHOLD", "QLAND", "QRTL", "QLOITER", "QHOVER"}   # allowed even on a stale view

# Parameters whose change in flight alters the motor outputs / the frame
ARMED_FORBIDDEN_PARAMS = ("FRAME_", "MOT_PWM_TYPE", "Q_FRAME_", "Q_M_PWM_TYPE", "SERVO_DSHOT", "SERVO_BLH", "CAN_", "BRD_", "SERIAL",
                          "INS_ACC", "INS_GYR", "AHRS_ORIENT", "COMPASS_ORIENT", "SCR_")


def _armed_param_blocked(name: str) -> bool:
    if name.startswith("SERVO") and name.endswith("_FUNCTION"):
        return True
    return name.startswith(ARMED_FORBIDDEN_PARAMS)


# Only these commands pass through the general command endpoint (/api/flight/command) (allow list). Arm/takeoff/goto/mode/
# emergency stop use their own guarded endpoints; commands such as flight termination (185), parachute (208), motor test (209),
# reposition (192) or parameter reset (storage, including 245) can never be sent this way.
ALLOWED_COMMANDS = {
    178: N_("change speed"), 179: N_("home position"), 181: N_("relay"), 183: N_("servo output"), 195: N_("ROI position"), 197: N_("reset ROI"),
    203: N_("camera trigger"), 205: "gimbal", 2000: N_("start photo"), 2001: N_("stop photo"), 2500: N_("start video"),
    2501: N_("stop video"), 241: N_("pre-flight calibration"), 42424: N_("compass calibration"),
    42425: N_("compass calibration accept"), 42426: N_("compass calibration cancel"), 42429: N_("accelerometer position confirmation"),
    246: N_("reboot"), 511: N_("message interval"), 512: N_("message request"), 520: N_("autopilot capabilities"),
}
# ArduPilot SERVOn_FUNCTION motor outputs: Motor1-8 = 33-40, Motor9-12 = 82-85, Motor13-32 = 160-179,
# planes: Throttle 70, ThrottleLeft/Right 73/74, BoostThrottle 81
MOTOR_FUNCTIONS = {*range(33, 41), *range(82, 86), *range(160, 180), 70, 73, 74, 81}


MAX_SPEED = 100.0        # m/s


def check_command(cmd: int, params: list[float], armed: bool, servo_function: float | None = None) -> None:
    p = list(params) + [0.0] * (7 - len(params))
    if cmd not in ALLOWED_COMMANDS:
        raise SafetyError(_("MAV_CMD {cmd} cannot be sent through the general command endpoint (not in the allow list) "
                            "— use the dedicated buttons for arm/takeoff/goto/mode/emergency stop", cmd=cmd), 403)
    for v in p:
        if not math.isfinite(v):
            raise SafetyError(_("The command parameter must be a number (NaN/Inf rejected)"), 422)
    if cmd == 178 and p[1] not in (-1, -2) and not 0 < p[1] <= MAX_SPEED:
        raise SafetyError(_("The speed must be above 0 and at most {max:g} m/s", max=MAX_SPEED), 422)
    if cmd == 183 and servo_function in MOTOR_FUNCTIONS:
        raise SafetyError(_("SERVO{p} is a motor output (function {servo_function}) — it cannot be driven with the "
                            "servo command", p=int(p[0]), servo_function=int(servo_function)), 403)
    if cmd in CALIBRATION_CMDS and armed:
        raise SafetyError(_("The vehicle is ARMED: {cmd} blocked — DISARM first", cmd=_(CALIBRATION_CMDS[cmd])))
    if cmd == CMD_REBOOT:
        if armed:
            raise SafetyError(_("The vehicle is ARMED: reboot blocked"))
        # ArduPilot compares parameter 6 after rounding it to float32 (GCS_Common.cpp, handle_preflight_reboot)
        if any(abs(v - FORCE_REBOOT_MAGIC) < 1 for v in p):
            raise SafetyError(_("A forced reboot (20190226) cannot be sent from the normal interface"), 403)
    if cmd == CMD_ARM:
        if int(p[1]) == FORCE_DISARM_MAGIC:
            raise SafetyError(_("A forced disarm is only possible through the emergency stop endpoint "
                                "(/api/flight/emergency-stop)"), 403)
        if int(p[0]) == 0 and armed:
            raise SafetyError(_("Use /api/flight/arm to DISARM (disarming in flight needs extra confirmation)"))
    if cmd == CMD_DO_SET_MODE:
        raise SafetyError(_("Use /api/flight/mode to change the mode"), 422)


def check_set_home(params: list[float], cur: tuple[float, float] | None, confirm: bool) -> None:
    """MAV_CMD_DO_SET_HOME: parameter 1 = 1 is the current position, 0 the position in parameters 5/6 (missing ones are sent as 0)."""
    p = list(params) + [0.0] * (7 - len(params))
    if p[0] == 1:
        return
    if p[0] != 0:
        raise SafetyError(_("Invalid coordinate"), 422)
    check_far("home", cur, (p[4], p[5]), confirm)


def check_never_written(name: str) -> None:
    if name == "FORMAT_VERSION":
        raise SafetyError(_("FORMAT_VERSION is not written: with another value ArduPilot erases ALL parameters and calibrations at the next start"))


def check_param_write(name: str, value: float, armed: bool, meta: dict | None, confirm: bool, have_all: bool) -> None:
    check_never_written(name)
    if not math.isfinite(value):
        raise SafetyError(_("{name}: the value must be a number", name=name), 422)
    if not have_all:
        raise SafetyError(_("The parameter list is not complete yet — writing is enabled once the full list has arrived"))
    if armed and _armed_param_blocked(name):
        raise SafetyError(_("{name}: a frame/motor output/sensor orientation parameter cannot be changed in flight (ARMED)", name=name))
    if confirm:
        return
    questions = [_("The vehicle is ARMED: writing {name} needs confirmation", name=name)] if armed else []
    rng = (meta or {}).get("r")
    if rng:
        try:
            # in the metadata the range can be a list ([lo, hi]) or a "lo..hi"/"lo hi" text
            parts = list(rng) if isinstance(rng, (list, tuple)) else str(rng).replace("..", " ").split()
            lo, hi = (float(x) for x in parts[:2])
        except (ValueError, TypeError):
            lo, hi = -math.inf, math.inf
        if not lo <= value <= hi:
            questions.append(_("{name}={v:g} is outside the documented range ({lo:g}..{hi:g}) — please confirm", name=name, v=value, lo=lo, hi=hi))
    if questions:
        raise SafetyError("; ".join(questions), need_confirm=True)


# ----------------------------------------------------------------- mission validation (gcs: mission_invalid_coordinates ...)
MAX_MISSION_ITEMS = 700
MAX_WP_DIST_M = float(os.environ.get("GCS_MAX_WP_DIST", "5000"))
MAX_ALT_M = 500.0
NAV_WITHOUT_POS = {20, 177, 178, 181, 182, 183, 184, 197, 203, 206, 205, 207, 208, 211, 212, 215, 218, 223, 3000, 112, 114, 115, 93, 92}
CMD_TAKEOFF, CMD_DO_JUMP, CMD_PHOTO = 22, 177, 203
# Without a position (0/0) ArduPilot does these where the vehicle is at that moment; for the first ones that is the usual form
STARTS_HERE = {22, 84, 188, 189}
HERE = STARTS_HERE | {17, 18, 19, 21, 31, 85, 94}
NEED_POSITION = {16, 82, 36, 179, 195, 201}
NUMBERS_XY = {202, 203, 1000, 42702, 42703}       # the two values in the place of the position are plain numbers
# Commands of which ArduPilot keeps the position and the altitude (AP_Mission::stored_in_location)
KEEPS_POSITION = {16, 17, 18, 19, 21, 22, 30, 31, 36, 82, 84, 85, 94, 179, 188, 189, 191, 195, 201}
MAX_QUESTIONS = 5            # shown at once; a longer list is not read
# What an altitude refers to (the *_INT frames are sent as their plain counterparts)
FRAMES_AMSL, FRAMES_RELATIVE, FRAMES_TERRAIN = {0, 5}, {3, 6}, {10, 11}
FLOAT32_MAX = 3.4e38


def _num(v) -> float:
    """The value of a JSON number that fits a MAVLink float; NaN for anything else (null, true/false, text, too large)."""
    return float(v) if type(v) in (int, float) and abs(v) <= FLOAT32_MAX else math.nan


def _int(v) -> int | None:
    n = _num(v)
    return int(n) if n.is_integer() else None


# ----------------------------------------------------------------- geofence / rally validation
FENCE_RETURN, FENCE_POLY_IN, FENCE_POLY_OUT, FENCE_CIRCLE_IN, FENCE_CIRCLE_OUT = 5000, 5001, 5002, 5003, 5004
RALLY_POINT = 5100
MAX_FENCE_ITEMS = 200
MAX_RALLY_ITEMS = 50


def _latlon(i: int, it: dict, what: str) -> tuple[float, float]:
    lat, lon = _num(it.get("lat")), _num(it.get("lon"))
    if math.isnan(lat) or math.isnan(lon):
        raise SafetyError(_("{what} {i}: coordinate is not a number", what=what, i=i), 422)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise SafetyError(_("{what} {i}: invalid coordinate", what=what, i=i), 422)
    if abs(lat) < 1e-7 and abs(lon) < 1e-7:
        raise SafetyError(_("{what} {i}: coordinate 0,0 — no position entered", what=what, i=i), 422)
    return lat, lon


def check_fence(items: list[dict], home: dict | None) -> list[str]:
    """Geofence items (MAVLink FENCE mission type). Polygon corners are consecutive; p1 of every corner is the corner count."""
    if len(items) > MAX_FENCE_ITEMS:
        raise SafetyError(_("Geofence too large ({items} > {MAX_FENCE_ITEMS} items)", items=len(items), MAX_FENCE_ITEMS=MAX_FENCE_ITEMS), 422)
    warn: list[str] = []
    i, returns = 0, 0
    while i < len(items):
        it = items[i]
        cmd = _int(it.get("command"))
        if cmd is None:
            raise SafetyError(_("Fence {i}: the command must be a number", i=i + 1), 422)
        lat, lon = _latlon(i + 1, it, "Fence")
        if cmd in (FENCE_POLY_IN, FENCE_POLY_OUT):
            n = _int(it.get("p1")) or 0
            if n < 3:
                raise SafetyError(_("Fence {i}: a polygon needs at least 3 corners (p1={n})", i=i + 1, n=n), 422)
            group = items[i:i + n]
            if len(group) < n or any(_int(g.get("command")) != cmd or _int(g.get("p1")) != n for g in group):
                raise SafetyError(_("Fence {i}: polygon corners must be consecutive and have the same corner count", i=i + 1), 422)
            for k, g in enumerate(group):
                _latlon(i + k + 1, g, "Fence")
            if home and home.get("lat") is not None:
                inside = point_in_polygon(home["lat"], home["lon"], [(float(g["lat"]), float(g["lon"])) for g in group])
                if cmd == FENCE_POLY_IN and not inside:
                    warn.append(_("Fence {i}: the home position is OUTSIDE the allowed polygon — the vehicle cannot ARM / "
                                  "the fence triggers at once", i=i + 1))
                elif cmd == FENCE_POLY_OUT and inside:
                    warn.append(_("Fence {i}: the home position is INSIDE the forbidden zone — the vehicle cannot ARM / "
                                  "the fence triggers at once", i=i + 1))
            i += n
            continue
        if cmd in (FENCE_CIRCLE_IN, FENCE_CIRCLE_OUT):
            r = _num(it.get("p1"))
            if not 1 <= r <= 100_000:
                raise SafetyError(_("Fence {i}: the circle radius must be 1–100000 m ({r})", i=i + 1, r=r), 422)
            if home and home.get("lat") is not None:
                inside = distance_m(home["lat"], home["lon"], lat, lon) <= r
                if cmd == FENCE_CIRCLE_IN and not inside:
                    warn.append(_("Fence {i}: the home position is OUTSIDE the allowed circle", i=i + 1))
                elif cmd == FENCE_CIRCLE_OUT and inside:
                    warn.append(_("Fence {i}: the home position is INSIDE the forbidden zone — the vehicle cannot ARM / "
                                  "the fence triggers at once", i=i + 1))
        elif cmd == FENCE_RETURN:
            returns += 1
            if returns > 1:
                raise SafetyError(_("A geofence can have at most one return point"), 422)
        else:
            raise SafetyError(_("Fence {i}: not a geofence command ({cmd})", i=i + 1, cmd=cmd), 422)
        i += 1
    return warn


def _fence_shapes(fence: list[dict]):
    """(allowed?, inside(lat, lon)) of every shape of an uploaded fence."""
    i = 0
    while i < len(fence):
        cmd, n = int(fence[i]["command"]), int(fence[i].get("p1") or 0)
        if cmd in (FENCE_POLY_IN, FENCE_POLY_OUT):
            poly = [(g["lat"], g["lon"]) for g in fence[i:i + max(n, 1)]]
            yield cmd == FENCE_POLY_IN, lambda lat, lon, poly=poly: point_in_polygon(lat, lon, poly)
            i += max(n, 1)
            continue
        if cmd in (FENCE_CIRCLE_IN, FENCE_CIRCLE_OUT):
            yield cmd == FENCE_CIRCLE_IN, lambda lat, lon, c=fence[i]: distance_m(c["lat"], c["lon"], lat, lon) <= c["p1"]
        i += 1


def _outside_fence(lat: float, lon: float, height: float, home: dict | None, alt_limit: float | None, radius: float | None, shapes: list[dict]) -> bool:
    if alt_limit is not None and height > alt_limit:
        return True
    if radius is not None and home and home.get("lat") is not None and distance_m(home["lat"], home["lon"], lat, lon) > radius:
        return True
    return any(inside(lat, lon) != allowed for allowed, inside in _fence_shapes(shapes))


def check_rally(items: list[dict], home: dict | None, fence: tuple[float | None, float | None, list[dict]] | None = None) -> list[str]:
    """fence: highest altitude, radius of the circle around home and shapes that a copter watches. It ignores a rally point outside of them."""
    if len(items) > MAX_RALLY_ITEMS:
        raise SafetyError(_("Too many rally points ({items} > {MAX_RALLY_ITEMS})", items=len(items), MAX_RALLY_ITEMS=MAX_RALLY_ITEMS), 422)
    warn = []
    for i, it in enumerate(items, start=1):
        if _int(it.get("command", RALLY_POINT)) != RALLY_POINT:
            raise SafetyError(_("Rally {i}: not a rally point command", i=i), 422)
        lat, lon = _latlon(i, it, "Rally")
        alt, frame = _num(it.get("alt")), _int(it.get("frame", 3))
        if frame not in FRAMES_AMSL | FRAMES_RELATIVE | FRAMES_TERRAIN:
            raise SafetyError(_("Item {i}: unknown altitude reference (frame {frame})", i=i, frame=frame), 422)
        if frame in FRAMES_AMSL:
            ground = _num((home or {}).get("alt"))
            if math.isnan(ground):
                raise SafetyError(_("Rally {i}: its altitude is above sea level, and the altitude of home is not known yet", i=i), 422)
            alt -= ground
        if not 0 < alt <= MAX_ALT_M:
            raise SafetyError(_("Rally {i}: the altitude must be 0–{MAX_ALT_M:g} m ({alt})", i=i, MAX_ALT_M=MAX_ALT_M, alt=alt), 422)
        if home and home.get("lat") is not None and distance_m(home["lat"], home["lon"], lat, lon) > MAX_WP_DIST_M:
            warn.append(_("Rally {i}: more than {MAX_WP_DIST_M:g} km from home", i=i, MAX_WP_DIST_M=MAX_WP_DIST_M / 1000))
        if fence and _outside_fence(lat, lon, alt, home, *fence):
            warn.append(_("Rally {i}: OUTSIDE the fence of the vehicle ({alt:.0f} m above home) — the vehicle will not use it", i=i, alt=alt))
    return warn


def _near(lon: float, ref: float) -> float:
    """The same longitude, written within 180 degrees of ref."""
    return lon - 360 * round((lon - ref) / 360)


def point_in_polygon(lat: float, lon: float, poly: list[tuple[float, float]]) -> bool:
    if poly:             # longitudes relative to the first corner: a polygon may cross the date line
        lon0 = poly[0][1]
        lon = _near(lon, lon0)
        poly = [(y, _near(x, lon0)) for y, x in poly]
    inside = False
    for k in range(len(poly)):
        (y1, x1), (y2, x2) = poly[k], poly[(k + 1) % len(poly)]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def distance_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(a)))      # min: rounding, for points on opposite sides of the earth


def check_mission(items: list[dict], home: dict | None, confirm: bool = False,
                  alt_limit: float | None = None, nav_without_pos: set[int] | None = None,
                  terrain_ok: bool = True, distance_sensor: bool = True, fence_radius: float | None = None) -> list[str]:
    """Raises SafetyError if invalid; the returned list holds the confirmed warnings."""
    nopos = nav_without_pos if nav_without_pos is not None else NAV_WITHOUT_POS
    if not items:
        raise SafetyError(_("The mission is empty — an empty mission would delete the one on the vehicle; to delete it "
                            "use 'Delete mission on vehicle'"), 422)
    if len(items) > MAX_MISSION_ITEMS:
        raise SafetyError(_("Mission too long ({items} > {MAX_MISSION_ITEMS} items)", items=len(items), MAX_MISSION_ITEMS=MAX_MISSION_ITEMS), 422)
    warn, asked_terrain = [], False
    limit = alt_limit or MAX_ALT_M
    for i, it in enumerate(items, start=1):
        cmd, frame = _int(it.get("command")), _int(it.get("frame", 3))
        lat, lon, alt = _num(it.get("lat", 0)), _num(it.get("lon", 0)), _num(it.get("alt", 0))
        if cmd is None or frame is None or not 0 <= cmd <= 65535:
            raise SafetyError(_("Item {i}: non-numeric field", i=i), 422)
        if any(math.isnan(v) for v in (lat, lon, alt)):
            raise SafetyError(_("Item {i}: NaN/Inf coordinate", i=i), 422)
        for k in ("p1", "p2", "p3", "p4"):
            if math.isnan(_num(it.get(k, 0))):
                raise SafetyError(_("Item {i}: {k} must be a number", i=i, k=k), 422)
        if cmd == CMD_DO_JUMP:
            target = _int(it.get("p1", 0))
            if target is None or not 1 <= target <= len(items):       # ArduPilot ends the mission at such a jump
                raise SafetyError(_("Item {i}: the jump target must be an item of the mission (1..{last})", i=i, last=len(items)), 422)
        if cmd == CMD_PHOTO and not any(_num(it.get(k, 0)) for k in ("p1", "p2", "p3", "p4", "lat", "lon")):
            warn.append(_("Item {i} (DO_DIGICAM_CONTROL) takes NO photo: \"Take a photo\" is 0", i=i))
        if cmd in nopos or cmd in NUMBERS_XY:
            continue
        nowhere = abs(lat) < 1e-7 and abs(lon) < 1e-7
        if nowhere and cmd not in HERE | NEED_POSITION:         # not in the list of this program, e.g. read from the vehicle: written as it is
            continue
        here = nowhere and cmd in HERE
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise SafetyError(_("Item {i}: coordinate out of range ({lat}, {lon})", i=i, lat=lat, lon=lon), 422)
        if nowhere and not here:
            raise SafetyError(_("Item {i}: coordinate 0,0 (Gulf of Guinea) — no position entered", i=i), 422)
        if frame not in FRAMES_AMSL | FRAMES_RELATIVE | FRAMES_TERRAIN:
            raise SafetyError(_("Item {i}: unknown altitude reference (frame {frame})", i=i, frame=frame), 422)
        if frame in FRAMES_TERRAIN and not terrain_ok:
            raise SafetyError(_("Item {i} uses a terrain altitude but the vehicle has no terrain data (TERRAIN_ENABLE) and "
                                "no distance sensor — it cannot continue the mission at this point; use a Relative altitude", i=i), 422)
        # TERRAIN_ENABLE only means that the vehicle asks for ground heights, and nothing here answers it
        if frame in FRAMES_TERRAIN and not distance_sensor and not asked_terrain:
            asked_terrain = True
            warn.append(_("Item {i} uses a terrain altitude, and this ground station sends no ground heights. If they are not "
                          "on the SD card of the vehicle, it does not arm, or stops at this item in flight", i=i))
        if frame not in FRAMES_AMSL and alt < 0:
            raise SafetyError(_("Item {i}: negative relative altitude ({alt} m)", i=i, alt=alt), 422)
        # an altitude above sea level can only be compared if the altitude of home is known
        height = alt - _num((home or {}).get("alt")) if frame in FRAMES_AMSL else alt
        if height > limit:
            warn.append(_("Item {i}: altitude {alt:g} m is above the limit ({limit:g} m)", i=i, alt=height, limit=limit))
        if frame in FRAMES_AMSL and height < 0:          # LAND too: a plane flies down to that height
            warn.append(_("Item {i}: {alt:g} m above sea level is {below:.0f} m BELOW home", i=i, alt=alt, below=-height))
        if here:
            if cmd not in STARTS_HERE:
                warn.append(_("Item {i} has no position: the vehicle does it where it is at that moment", i=i))
            continue
        if home and home.get("lat") is not None:
            d = distance_m(home["lat"], home["lon"], lat, lon)
            if fence_radius is not None and d > fence_radius:
                warn.append(_("Item {i} is {d:.0f} m from home, OUTSIDE the circle fence of the vehicle ({r:.0f} m): there it breaks off the mission", i=i, d=d, r=fence_radius))
            elif d > MAX_WP_DIST_M:
                warn.append(_("Item {i} is {d:.1f} km from home (limit {MAX_WP_DIST_M:g} km)", i=i, d=d / 1000, MAX_WP_DIST_M=MAX_WP_DIST_M / 1000))
    if warn and not confirm:                   # all of them: one "yes" confirms the whole mission
        shown = "; ".join(warn[:MAX_QUESTIONS]) + (_(" (and {n} more)", n=len(warn) - MAX_QUESTIONS) if len(warn) > MAX_QUESTIONS else "")
        raise SafetyError(shown + _(" — confirm if this is intended"), need_confirm=True)
    return warn


def check_takeoff_alt(alt: float, limit: float | None, confirm: bool) -> None:
    if not math.isfinite(alt) or alt < 1:
        raise SafetyError(_("The takeoff altitude must be at least 1 m"), 422)
    if alt > (limit or 120) and not confirm:
        raise SafetyError(_("Takeoff altitude {alt:g} m, limit {limit:g} m — please confirm", alt=alt, limit=limit or 120), need_confirm=True)


GOTO_CONFIRM_M = float(os.environ.get("GCS_GOTO_CONFIRM_M", "1000"))
HOME_CONFIRM_M = 500.0


def check_circle_fence(home: dict | None, target: tuple[float, float], radius: float | None, confirm: bool) -> None:
    if radius is None or confirm or not home:
        return
    d = distance_m(home["lat"], home["lon"], *target)
    if d > radius:
        raise SafetyError(_("The target is {d:.0f} m from home, OUTSIDE the circle fence of the vehicle ({r:.0f} m)", d=d, r=radius), need_confirm=True)


def check_far(kind: str, cur: tuple[float, float] | None, target: tuple[float, float], confirm: bool) -> None:
    lat, lon = target
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise SafetyError(_("Invalid coordinate"), 422)
    if abs(lat) < 1e-7 and abs(lon) < 1e-7:
        raise SafetyError(_("Coordinate 0,0 rejected"), 422)
    if cur is None or confirm:
        return
    d = distance_m(cur[0], cur[1], lat, lon)
    limit = GOTO_CONFIRM_M if kind == "goto" else HOME_CONFIRM_M
    if d > limit:
        raise SafetyError(_("The target is {d:.0f} m from the vehicle (limit without confirmation {limit:.0f} m) — "
                            "please confirm", d=d, limit=limit), need_confirm=True)


# ----------------------------------------------------------------- stale view (host_client: hidden_tab_stale_telemetry_command)
STALE_VIEW_MS = 2500


def check_view(seen_mode: str | None, seen_age_ms: str | None, actual_mode: str | None, target_mode: str | None = None) -> None:
    """Reject the command if the operator is acting on an old view. Switching to a safe mode is always allowed."""
    if target_mode in SAFE_MODES:
        return
    if seen_age_ms is None or seen_mode is None:
        raise SafetyError(_("The command was sent without a current operator view (no X-GCS-Seen-*) — try again from "
                            "the flight screen"))
    try:
        age = float(seen_age_ms)
    except ValueError:
        age = math.inf
    if not 0 <= age <= STALE_VIEW_MS:           # NaN and a negative age are not a view of this moment either
        raise SafetyError(_("The telemetry on screen is {age:.1f} s old — try again once the view has refreshed", age=age / 1000))
    if seen_mode and actual_mode and seen_mode != actual_mode:
        raise SafetyError(_("The vehicle mode has changed ({seen_mode} → {actual_mode}) — check the situation and try again", seen_mode=seen_mode, actual_mode=actual_mode))


# ----------------------------------------------------------------- web security (gcs: csrf / dns rebinding / lan)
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


def _given_tokens(headers: dict) -> list[str]:
    kind, _sep, value = (headers.get("authorization") or "").partition(" ")
    if kind.lower() == "basic":              # what a browser sends after it has asked: user:password
        try:
            value = base64.b64decode(value, validate=True).decode("utf-8").partition(":")[2]
        except ValueError:
            value = ""
    return [headers.get("x-gcs-token") or "", value if kind.lower() in ("basic", "bearer") else ""]


def check_request(method: str, path: str, headers: dict, client_ip: str | None) -> tuple[int, str] | None:
    """None = allowed; otherwise (http code, description)."""
    host = _host_only(headers.get("host", ""))
    if host not in allowed_hosts():
        return 421, _("Host '{host}' is not allowed (DNS rebinding protection; add it with GCS_ALLOWED_HOSTS)", host=host)
    token = os.environ.get("GCS_TOKEN")
    if not is_loopback(client_ip):
        if not token:
            return 403, _("Network access is off: set GCS_TOKEN")
        if not any(hmac.compare_digest(given.encode(), token.encode()) for given in _given_tokens(headers)):
            return 401, _("Unauthorised: X-GCS-Token required")
    if method in ("POST", "PUT", "DELETE", "PATCH") and path.startswith("/api/"):
        origin = headers.get("origin")
        if origin and _host_only(origin.split("://", 1)[-1]) not in allowed_hosts():
            return 403, _("Origin '{origin}' is not allowed (CSRF protection)", origin=origin)
        if headers.get(CSRF_HEADER) != "1":
            return 403, _("Missing X-GCS-Request header (CSRF protection)")
    return None


CSP = ("default-src 'self'; script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
       "style-src 'self' 'unsafe-inline' https://unpkg.com; img-src 'self' data: blob: https: http:; "
       "media-src 'self' blob: https: http:; connect-src 'self' https: http:; frame-src https: http:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
