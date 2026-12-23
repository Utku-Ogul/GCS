"""Flight data + commands + mission protocol — for the web GCS screen.

Messages from the Vehicle reader thread are processed in `handle` (under the Vehicle._cv lock).
"""
from __future__ import annotations

import math
import re
import threading
import time

from pymavlink import mavutil

from . import safety
from .safety import FORCE_DISARM_MAGIC, SAFE_MODES, distance_m
from .settings import SETTINGS
from .vehicle import clean_text, SOURCE_COMPONENT, SOURCE_SYSTEM, VEHICLE, Vehicle, VehicleError
from .i18n import N_, _

M = mavutil.mavlink

ARMING_DELAY = 2.3
STREAM_TIMEOUT = 3.0
ASK_AGAIN_MAX_S = 30.0       # a message that never comes (no home yet, no such sensor) is asked for ever more rarely, down to this
# Telemetry that is requested: message -> times per second
STREAMS = {"ATTITUDE": 15, "GLOBAL_POSITION_INT": 5, "VFR_HUD": 4, "SYS_STATUS": 2, "GPS_RAW_INT": 2, "NAV_CONTROLLER_OUTPUT": 2,
           "MISSION_CURRENT": 1, "EKF_STATUS_REPORT": 1, "RC_CHANNELS": 5, "HOME_POSITION": 0.5, "SERVO_OUTPUT_RAW": 2, "VIBRATION": 2,
           "BATTERY_STATUS": 1, "SYSTEM_TIME": 1, "SCALED_PRESSURE": 1, "RAW_IMU": 2, "LOCAL_POSITION_NED": 4, "POWER_STATUS": 1}
GPS2 = {"GPS2_RAW": 1}                     # only from a vehicle that has a second receiver
CAL_STREAMS = {"MAG_CAL_PROGRESS": 2, "MAG_CAL_REPORT": 1}      # only after a compass calibration was started here: ArduCopter sends them on request
# What a pilot looks at: when it stops, the screen has to say that it shows old values
SHOWN = {"attitude": "ATTITUDE", "position": "GLOBAL_POSITION_INT", "speed": "VFR_HUD", "gps": "GPS_RAW_INT", "ekf": "EKF_STATUS_REPORT",
         "battery": "SYS_STATUS"}
OLD_AFTER_S = 5.0            # as for the heartbeat: then the link counts as lost
FIRST_AFTER_S = 10.0         # so long the first value may take after connecting
REPEATABLE = {M.MAV_CMD_DO_SET_MODE, M.MAV_CMD_COMPONENT_ARM_DISARM, M.MAV_CMD_DO_FENCE_ENABLE, M.MAV_CMD_DO_REPOSITION,
              M.MAV_CMD_DO_CHANGE_ALTITUDE, M.MAV_CMD_DO_CHANGE_SPEED, M.MAV_CMD_DO_SET_HOME}      # sending them twice changes nothing
MISSION_RESTS = {2, 5}      # MISSION_STATE: not started, complete
NOT_OFFERED = {"POSITION", "OF_LOITER", "RATE_ACRO", "INITIALISING"}      # pymavlink knows them, ArduPilot has no such modes (any more)
SPEED_MODES = {"GUIDED", "AUTO", "RTL", "SMART_RTL", "CIRCLE"}
REASON_S = 0.8            # how long the reason of a refusal may take
STARTUP = re.compile(r"^(EKF\d? ?IMU|EKF\d IMU|AHRS: |Field Elevation|GPS \d|RCOut|Barometer \d|Airspeed \d|Arming motors|Disarming|Throttle armed)")     # never the reason of a refusal
REPEAT_S = 0.5
MODE_ASKED_S = 10.0          # a change to the mode we asked for within this time is ours
# Mission commands offered in the UI: id -> (name, {param: label}, uses a position). Only fields that ArduPilot stores (AP_Mission.cpp);
# p5 is the first of the two numbers in the place of the position. The fields of ArduPlane are in PLANE_FIELDS where they differ.
MISSION_COMMANDS = {
    16: ("WAYPOINT", {"p1": N_("Hold (s)")}, True),
    82: ("SPLINE_WAYPOINT", {"p1": N_("Hold (s)")}, True),
    22: ("TAKEOFF", {}, True),
    17: ("LOITER_UNLIM", {}, True),
    18: ("LOITER_TURNS", {"p1": N_("Turns"), "p3": N_("Radius (m)")}, True),
    19: ("LOITER_TIME", {"p1": N_("Time (s)")}, True),
    31: ("LOITER_TO_ALT", {}, True),
    20: ("RETURN_TO_LAUNCH", {}, False),
    21: ("LAND", {}, True),
    84: ("VTOL_TAKEOFF", {}, True),
    85: ("VTOL_LAND", {"p1": N_("Descent (0=auto, 1=as a plane, 2=hovering)")}, True),
    94: ("PAYLOAD_PLACE", {"p1": N_("Max descent (m)")}, True),
    93: ("DELAY", {"p1": N_("Time (s)")}, False),
    92: ("GUIDED_ENABLE", {"p1": N_("On=1/Off=0")}, False),
    112: ("CONDITION_DELAY", {"p1": N_("Time (s)")}, False),
    114: ("CONDITION_DISTANCE", {"p1": N_("Distance (m)")}, False),
    115: ("CONDITION_YAW", {"p1": N_("Angle (°)"), "p2": N_("Speed (°/s)"), "p3": N_("Direction -1/1"), "p4": N_("Relative=1")}, False),
    177: ("DO_JUMP", {"p1": N_("Target WP"), "p2": N_("Repeat")}, False),
    178: ("DO_CHANGE_SPEED", {"p1": N_("Type (0=air,1=ground)"), "p2": N_("Speed (m/s)")}, False),
    179: ("DO_SET_HOME", {"p1": N_("Current position=1")}, True),
    181: ("DO_SET_RELAY", {"p1": N_("Relay no"), "p2": N_("State 0/1")}, False),
    182: ("DO_REPEAT_RELAY", {"p1": N_("Relay no"), "p2": N_("Count"), "p3": N_("Time (s)")}, False),
    183: ("DO_SET_SERVO", {"p1": N_("Servo no"), "p2": "PWM"}, False),
    184: ("DO_REPEAT_SERVO", {"p1": N_("Servo no"), "p2": "PWM", "p3": N_("Count"), "p4": N_("Time (s)")}, False),
    189: ("DO_LAND_START", {}, True),
    201: ("DO_SET_ROI", {}, True),
    197: ("DO_SET_ROI_NONE", {}, False),
    203: ("DO_DIGICAM_CONTROL", {"p5": N_("Take a photo=1")}, False),
    206: ("DO_SET_CAM_TRIGG_DIST", {"p1": N_("Distance (m)"), "p3": N_("Trigger now=1")}, False),
    205: ("DO_MOUNT_CONTROL", {"p1": "Pitch (°)", "p2": "Roll (°)", "p3": "Yaw (°)"}, False),
    207: ("DO_FENCE_ENABLE", {"p1": N_("On=1/Off=0")}, False),
    208: ("DO_PARACHUTE", {"p1": N_("0=off 1=on 2=release")}, False),
    211: ("DO_GRIPPER", {"p1": N_("Gripper no"), "p2": N_("0=release 1=grab")}, False),
    212: ("DO_AUTOTUNE_ENABLE", {"p1": N_("On=1/Off=0")}, False),
    215: ("DO_SET_RESUME_REPEAT_DIST", {"p1": N_("Distance (m)")}, False),
    218: ("DO_AUX_FUNCTION", {"p1": N_("Function (RCx_OPTION)"), "p2": N_("0=low 1=middle 2=high")}, False),
    223: ("DO_ENGINE_CONTROL", {"p1": N_("Start=1/Stop=0"), "p2": N_("Cold start=1"), "p3": N_("Height before the start (m)")}, False),
    3000: ("DO_VTOL_TRANSITION", {"p1": N_("3=hover 4=fly as a plane")}, False),
}
TURN_RADIUS = N_("Radius (m), minus = to the left")
PLANE_FIELDS = {16: {"p2": N_("Reached within (m)"), "p3": N_("Fly past at (m)")}, 17: {"p3": TURN_RADIUS}, 18: {"p1": N_("Turns"), "p3": TURN_RADIUS},
                19: {"p1": N_("Time (s)"), "p3": N_("-1 = to the left")}, 31: {"p2": TURN_RADIUS}, 22: {"p1": N_("Lowest pitch (°)")},
                21: {"p1": N_("Climb to this if aborted (m)")}}
COPTER_ONLY, PLANE_ONLY = {82, 92}, {84, 85, 212, 223, 3000}
NAV_WITHOUT_POS = {k for k, v in MISSION_COMMANDS.items() if not v[2]}
# The _INT names of the altitude frames; a mission item always has integer coordinates (0 sea level, 3 above home, 10 above terrain)
MISSION_FRAMES = {0: 0, 3: 3, 10: 10, 5: 0, 6: 3, 11: 10}
# What the vehicle itself is doing: taken from its autopilot only
STATE = frozenset({"ATTITUDE", "GLOBAL_POSITION_INT", "VFR_HUD", "SYS_STATUS", "GPS_RAW_INT", "NAV_CONTROLLER_OUTPUT", "MISSION_CURRENT",
                   "HOME_POSITION", "EKF_STATUS_REPORT", "RC_CHANNELS"})
SEVERITY = ["EMERG", "ALERT", "CRIT", "ERR", "WARN", "NOTICE", "INFO", "DEBUG"]


def _result_name(enum: str, value: int) -> str:
    """Name of a result; a newer autopilot may send a number that pymavlink does not know."""
    entry = M.enums[enum].get(value)
    return entry.name if entry else str(value)


def _known(value):
    """NaN and infinity ("unknown") cannot be written as JSON: one such field would stop the whole display."""
    return None if isinstance(value, float) and not math.isfinite(value) else value


def _number(item: dict, key: str, i: int, default: float | None = None) -> float:
    v = item.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) <= 3.4e38:       # NaN, or too large for a float32
        raise VehicleError(_("Item {i}: {k} must be a number", i=i, k=key))
    return v


def _wire_items(items: list[dict], mt: int) -> list[dict]:
    """Complete items, ready to be sent. Checked before the upload starts: MISSION_COUNT already shortens the mission on the vehicle."""
    out = []
    for i, it in enumerate(items, start=1):
        cmd = _number(it, "command", i)
        if cmd != int(cmd) or not 0 <= cmd <= 65535:
            raise VehicleError(_("Item {i}: {k} must be a number", i=i, k="command"))
        no_pos = 0 if mt == 0 and (cmd in NAV_WITHOUT_POS or cmd in safety.HERE or cmd not in MISSION_COMMANDS) else None
        lat, lon = _number(it, "lat", i, no_pos), _number(it, "lon", i, no_pos)
        numbers = mt == 0 and cmd in safety.NUMBERS_XY
        if not (abs(lat) < 2**31 and abs(lon) < 2**31 if numbers else -90 <= lat <= 90 and -180 <= lon <= 180):
            raise VehicleError(_("Item {i}: coordinate out of range ({lat}, {lon})", i=i, lat=lat, lon=lon))
        if mt != 1:
            frame = MISSION_FRAMES.get(_number(it, "frame", i, M.MAV_FRAME_GLOBAL_RELATIVE_ALT))
            if frame is None:
                raise VehicleError(_("Item {i}: unknown altitude reference (frame {frame})", i=i, frame=it["frame"]))
        else:                                    # a fence has no altitude
            frame = M.MAV_FRAME_GLOBAL
        scale = 1 if numbers else 1e7
        out.append({"command": int(cmd), "frame": frame, "lat": lat, "lon": lon, "x": int(round(lat * scale)), "y": int(round(lon * scale)),
                    **{k: float(_number(it, k, i, 0)) for k in ("p1", "p2", "p3", "p4", "alt")}})
    return out


class NoAnswer(VehicleError):
    pass


class Flight:
    def __init__(self, vehicle: Vehicle) -> None:
        self.v = vehicle
        self._turns = threading.Lock()
        self._broken: dict[tuple, int] = {}        # vehicles with a half written mission; still true after a disconnect
        vehicle.hooks.append(self.handle)
        getattr(vehicle, "reboot_hooks", []).append(self.forget_boot)
        self.reset()

    def reset(self) -> None:
        self.t: dict = {}            # latest telemetry
        self.raw: dict[str, dict] = {}   # latest state of every message type (for the Status / Graph panels)
        self.home: dict | None = None
        self.messages: list[dict] = []
        self._chunk: tuple[int, int, dict] = (0, 0, {})      # id and part of the last text, and where it stands
        self.acks: dict[int, tuple[int, float]] = {}
        self.mode = None
        self.custom_mode = None
        self._mis: dict = {}
        self._streams_for = None
        self._attitude_at = self._asked_at = self._streams_since = 0.0
        self._arrived: dict[str, float] = {}       # message of STREAMS -> when the last one came
        self._asks: dict[str, tuple[float, float]] = {}      # -> when it was asked for, and how long to wait for it
        self._boot_ms = 0
        self._newest: dict[int, object] = {}
        self._order: object = object()             # what the operator ordered last; also new for the next vehicle
        self._modes_asked: dict[int, float] = {}
        self.foreign_mode: dict | None = None      # last change of an armed vehicle that nobody asked for here: failsafe, radio, another GCS
        self._uid: tuple | None = None             # serial number of the autopilot
        self._aim: dict = {}                       # where the operator has sent it in GUIDED: alt, and lat/lon if there is a target
        self._speed: float | None = None           # that the operator chose for this flight, m/s
        self._was_armed = False
        self.mission_n = 0                         # counts the changes of last_mission
        self.fence: list[dict] = []                # shapes on the vehicle, as far as they were read or written here
        self._accel: tuple[int, float] | None = None       # position the accelerometer calibration asks for (or its result), and when
        self._compasses: dict[int, dict] = {}      # calibration of each compass
        self._compass_cal = False                  # it was started here and has not ended for all of them
        self._cal_at = -math.inf                   # last start or end: what arrives just after it may still be from before
        self._picked = False                       # the operator chose the mission item for the next start
        self.last_mission: dict | None = None      # what observers see; downloading again would transmit

    @property
    def mission_broken(self) -> bool:
        """A transfer stopped in the middle: the vehicle holds the beginning of the new and the end of the old mission."""
        n = self.v.target_system
        return n in self._broken.values() if self._uid is None else self._uid in self._broken or self._broken.get(()) == n

    @mission_broken.setter
    def mission_broken(self, broken: bool) -> None:
        if broken:
            self._broken[self._uid or ()] = self.v.target_system
        elif self._uid is None:
            self._broken = {k: n for k, n in self._broken.items() if n != self.v.target_system}
        else:
            self._broken.pop(self._uid, None)
            self._broken.pop((), None)

    def forget_boot(self) -> None:
        """The vehicle restarted: it has forgotten the stream requests, and home may be somewhere else when it is set again."""
        self.home = self._streams_for = None
        self.fence = []
        self.remember(None)
        self._arrived.clear()

    def remember(self, mission: dict | None) -> None:
        self.last_mission = mission
        self.mission_n += 1

    # ------------------------------------------------------------------ telemetry
    def handle(self, msg) -> None:
        t = msg.get_type()
        if t in STATE and msg.get_srcComponent() not in (0, self.v.target_component or M.MAV_COMP_ID_AUTOPILOT1):
            return                                 # a gimbal or a companion computer with the ID of the vehicle: not where the vehicle is
        if t not in ("PARAM_VALUE", "BAD_DATA", "FILE_TRANSFER_PROTOCOL", "LOG_DATA", "LOG_ENTRY") and not t.startswith("MISSION_ITEM"):
            d = msg.to_dict()
            d.pop("mavpackettype", None)
            self.raw[t] = {k: v for k, v in d.items() if isinstance(v, (int, float))}
        if t in STREAMS or t in CAL_STREAMS:
            self._arrived[t] = time.monotonic()
        d = self.t
        now = getattr(msg, "_timestamp", None) or time.time()      # the recorded time during a replay
        if t == "HEARTBEAT":
            if msg.autopilot != M.MAV_AUTOPILOT_ARDUPILOTMEGA:
                return
            before, changed = self.mode, self.custom_mode not in (None, msg.custom_mode)
            self.custom_mode = msg.custom_mode
            self.mode = (mavutil.mode_mapping_bynumber(1 if self.v.kind == "plane" else msg.type) or {}).get(msg.custom_mode, str(msg.custom_mode))
            if (changed and msg.base_mode & M.MAV_MODE_FLAG_SAFETY_ARMED
                    and time.monotonic() - self._modes_asked.get(msg.custom_mode, -math.inf) > MODE_ASKED_S):
                self.foreign_mode = {"n": (self.foreign_mode or {"n": 0})["n"] + 1, "from": before, "to": self.mode}
            d["system_status"] = msg.system_status
            armed = bool(msg.base_mode & M.MAV_MODE_FLAG_SAFETY_ARMED)
            if armed:
                self._picked = False                   # the choice was for this flight
            if not armed or self.mode != "GUIDED":
                self._aim = {}
            if self._was_armed and not armed:
                self._speed = None
            self._was_armed = armed
        elif t == "ATTITUDE":
            self._attitude_at = time.monotonic()
            wrapped = (msg.time_boot_ms - self._boot_ms) % 2**32 < 600_000         # after 49.7 days the counter goes on at 0
            if msg.time_boot_ms + 5000 < self._boot_ms and not wrapped:
                self.forget_boot()                     # the clock of the vehicle started again
                self.v.read_again(booted=time.monotonic() - msg.time_boot_ms / 1000)
            self._boot_ms = msg.time_boot_ms
            d.update(roll=math.degrees(msg.roll), pitch=math.degrees(msg.pitch), yaw=math.degrees(msg.yaw) % 360,
                     att_time=now)
        elif t == "GLOBAL_POSITION_INT":
            known = msg.lat or msg.lon             # ArduPilot sends 0/0 while it has no position
            d.update(lat=msg.lat / 1e7 if known else None, lon=msg.lon / 1e7 if known else None, alt=msg.relative_alt / 1000, alt_amsl=msg.alt / 1000,
                     vz=-msg.vz / 100, pos_time=now)
            if msg.hdg != 65535:
                d["heading"] = msg.hdg / 100
        elif t == "VFR_HUD":
            d.update(groundspeed=msg.groundspeed, airspeed=msg.airspeed, climb=msg.climb,
                     throttle=msg.throttle, heading=msg.heading)
        elif t == "SYS_STATUS":
            d.update(voltage=msg.voltage_battery / 1000 if msg.voltage_battery != 65535 else None,
                     current=msg.current_battery / 100 if msg.current_battery != -1 else None,         # below 0: it is being charged
                     battery=msg.battery_remaining if msg.battery_remaining >= 0 else None,
                     batt_time=now)
        elif t == "GPS_RAW_INT":
            d.update(fix=msg.fix_type, sats=msg.satellites_visible if msg.satellites_visible != 255 else None,
                     hdop=msg.eph / 100 if msg.eph != 65535 else None)
        elif t == "GPS2_RAW":
            d.update(fix2=msg.fix_type, sats2=msg.satellites_visible if msg.satellites_visible != 255 else None)
        elif t == "NAV_CONTROLLER_OUTPUT":
            d.update(wp_dist=msg.wp_dist, target_bearing=msg.target_bearing)
        elif t == "MISSION_CURRENT":
            d["wp_current"] = msg.seq
        elif t == "HOME_POSITION":
            if msg.latitude or msg.longitude:
                self.home = {"lat": msg.latitude / 1e7, "lon": msg.longitude / 1e7, "alt": msg.altitude / 1000}
        elif t == "EKF_STATUS_REPORT":
            d["ekf_ok"] = (bool(msg.flags & M.EKF_POS_HORIZ_ABS) and not msg.flags & M.EKF_GPS_GLITCHING
                           and all(v < 1 for v in (msg.velocity_variance, msg.pos_horiz_variance, msg.pos_vert_variance, msg.compass_variance)))
        elif t == "RC_CHANNELS":
            d["rssi"] = msg.rssi if msg.rssi != 255 else None
        elif t == "STATUSTEXT":
            text = clean_text(msg.text)
            if msg.id and msg.chunk_seq and self._chunk[:2] == (msg.id, msg.chunk_seq - 1):       # the rest of a long text
                self._chunk = (msg.id, msg.chunk_seq, first := self._chunk[2])
                first["text"] = first["text"].ljust(50 * msg.chunk_seq) + text
                return
            self.messages.append({"t": now, "sev": SEVERITY[min(msg.severity, 7)], "text": text})
            self._chunk = (msg.id, msg.chunk_seq, self.messages[-1])
            del self.messages[:-200]
        elif t == "AUTOPILOT_VERSION":
            uid = (msg.uid, bytes(msg.uid2))
            if self._uid not in (None, uid):           # the first one was switched off, and this one has the same system ID
                self.forget_boot()
                self.v.read_again()
                self.messages.append({"t": now, "sev": SEVERITY[4], "text": "GCS: ANOTHER VEHICLE answers on this link, its parameters are being read"})
            self._uid = uid
        elif t == "COMMAND_ACK":
            # only the autopilot's answer to us: a gimbal answers too, and other ground stations get answers on the same link
            if (msg.get_srcComponent() not in (0, self.v.target_component or M.MAV_COMP_ID_AUTOPILOT1)
                    or msg.target_system not in (0, SOURCE_SYSTEM) or msg.target_component not in (0, SOURCE_COMPONENT)):
                return
            self.acks[msg.command] = (msg.result, time.monotonic())   # not affected by system clock jumps
        elif t == "COMMAND_LONG" and msg.command == M.MAV_CMD_ACCELCAL_VEHICLE_POS and self._from_autopilot(msg):
            self._accel = (int(msg.param1), time.monotonic())
        elif t in CAL_STREAMS and self._from_autopilot(msg) and time.monotonic() - self._cal_at > 1:
            c = self._compasses.setdefault(msg.compass_id, {"id": msg.compass_id})
            if t == "MAG_CAL_PROGRESS":
                c.update(pct=msg.completion_pct, attempt=msg.attempt, result=None)
            else:
                c.update(pct=100, result=msg.cal_status, fitness=_known(msg.fitness), saved=bool(msg.autosaved))
                self._compass_cal &= any(msg.cal_mask >> k & 1 and self._compasses.get(k, {}).get("result") is None for k in range(8))
        elif t in ("MISSION_COUNT", "MISSION_ITEM_INT", "MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"):
            if getattr(msg, "target_system", SOURCE_SYSTEM) == SOURCE_SYSTEM:   # ignore QGC's mission traffic
                self._mis.setdefault("inbox", []).append(msg)

    def _from_autopilot(self, msg) -> bool:
        return msg.get_srcComponent() in (0, self.v.target_component or M.MAV_COMP_ID_AUTOPILOT1)

    def calibrate(self, cmd: int, *params: float) -> str:
        """The calibrations that take several steps, and what the vehicle says about them."""
        accel = cmd == M.MAV_CMD_PREFLIGHT_CALIBRATION and params[4:5] == (1,)
        if accel and self.calibration()["accel"]["position"]:
            raise VehicleError(_("The accelerometer calibration is still running and waits for the marked position. To begin again from the "
                                 "first one, reboot the autopilot"))
        if cmd == M.MAV_CMD_DO_ACCEPT_MAG_CAL and any(c["result"] is None for c in self._compasses.values()):
            raise VehicleError(_("The compass calibration is still running: accepting now would end it. The result is stored by itself"))
        if cmd == M.MAV_CMD_DO_ACCEPT_MAG_CAL and not self._compasses:
            raise VehicleError(_("Nothing to accept: no compass was calibrated"))
        seen, before = list(self.messages), self.calibration()["accel"]["position"]
        try:
            # the gyros are measured until the vehicle stands still, at most 30 s, and the answer comes after that
            out = self.command(cmd, *params, timeout=35 if cmd == M.MAV_CMD_PREFLIGHT_CALIBRATION and not accel else 3)
        except NoAnswer:
            # only the answer got lost if the vehicle now asks for the next position
            if cmd != M.MAV_CMD_ACCELCAL_VEHICLE_POS or not self.v._wait(lambda: self._accel and self._accel[0] not in (0, before), 1.5):
                raise
            out = "ok"
        if cmd == M.MAV_CMD_DO_START_MAG_CAL:
            # "Compass cal requires reboot after priority change": accepted, but the compasses that were moved do not take part
            self.v._wait(lambda: any("requires reboot" in m["text"] for m in self.messages[-5:]), REASON_S)
            if text := next((m["text"] for m in self.messages if "requires reboot" in m["text"] and not any(m is s for s in seen)), None):
                raise VehicleError(text)
        if accel:
            self._accel = None
        if cmd in (M.MAV_CMD_DO_START_MAG_CAL, M.MAV_CMD_DO_CANCEL_MAG_CAL):
            self._compasses, self._cal_at, self._compass_cal = {}, time.monotonic(), cmd == M.MAV_CMD_DO_START_MAG_CAL
            for name in CAL_STREAMS:
                self._asks.pop(name, None)
        return out

    def calibration(self) -> dict:
        pos, at = self._accel or (0, -math.inf)
        fresh = time.monotonic() - at < 10                 # asked for once per second, not while it measures
        return {"accel": {"position": pos if fresh and 1 <= pos <= 6 else None,
                          "result": {M.ACCELCAL_VEHICLE_POS_SUCCESS: "success", M.ACCELCAL_VEHICLE_POS_FAILED: "failed"}.get(pos)},
                "compass": [self._compasses[k] for k in sorted(self._compasses)], "compass_started": self._compass_cal}

    def ensure_streams(self) -> None:
        """Requests the telemetry: everything once per connection and again when it has stopped or the vehicle has restarted (after a
        reboot the vehicle forgets the request and the display would freeze on the last values), and each message again that does not
        come: a radio link loses requests, and without GPS or EKF their alarms could not come either."""
        v, now = self.v, time.monotonic()
        if not v.connected:
            return
        two = v.params.get("GPS2_TYPE", v.params.get("GPS_TYPE2")) or 0
        rates = {**STREAMS, **({"ADSB_VEHICLE": 5} if SETTINGS.get("adsb") else {}), **(GPS2 if two >= 1 else {}), **(CAL_STREAMS if self._compass_cal else {})}
        link = (v.url, v.target_system)
        flowing = now - max(self._attitude_at, self._asked_at) < STREAM_TIMEOUT
        if self._streams_for == link and flowing:
            due = [n for n in rates if (self._overdue(n, rates[n], now) if n in self._asks else n in CAL_STREAMS or n in GPS2)]
        else:
            if self._streams_for != link:
                self._streams_since = now
            self._streams_for, self._asked_at, due = link, now, list(rates)
        for name in due:
            _at, wait = self._asks.get(name, (0.0, 0.0))
            self._asks[name] = (now, self._patience(rates[name]) if self._came(name) or not wait else min(2 * wait, ASK_AGAIN_MAX_S))
            v.mav.command_long_send(v.target_system, v.target_component, M.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                                    getattr(M, f"MAVLINK_MSG_ID_{name}"), int(1e6 / rates[name]), 0, 0, 0, 0, 0)

    @staticmethod
    def _patience(hz: float) -> float:
        return max(STREAM_TIMEOUT, 6 / hz)

    def _came(self, name: str) -> bool:
        """At least once since it was asked for."""
        return self._arrived.get(name, -math.inf) >= self._asks[name][0] if name in self._asks else False

    def _overdue(self, name: str, hz: float, now: float) -> bool:
        at, wait = self._asks[name]
        return now - self._arrived[name] >= self._patience(hz) if self._came(name) else now - at >= wait

    def silent(self) -> dict[str, float | None]:
        """What does not come (any more) although the vehicle is connected: name -> seconds since the last one, None: it never came.
        A heartbeat alone says that the link is there, not that the picture is current."""
        now, out = time.monotonic(), {}
        if not self.v.connected or self._streams_for is None:
            return out
        for name, message in SHOWN.items():
            last = self._arrived.get(message)
            if last is None:
                if now - self._streams_since > FIRST_AFTER_S:
                    out[name] = None
            elif now - last > max(OLD_AFTER_S, 6 / STREAMS[message]):
                out[name] = round(now - last, 1)
        return out

    def state(self, request_streams: bool = True) -> dict:
        if request_streams:
            self.ensure_streams()
        v = self.v
        modes = mavutil.mode_mapping_bynumber(v.mode_type) or {}
        heli = v.mode_type == M.MAV_TYPE_HELICOPTER
        d = {k: _known(x) for k, x in self.t.items()}
        if self.home and d.get("lat") is not None:
            d["home_dist"] = distance_m(self.home["lat"], self.home["lon"], d["lat"], d["lon"])
        return {
            "connected": v.connected, "armed": v.armed, "mode": self.mode, "firmware": v.fw_version,
            "modes": sorted(m for m in modes.values() if m not in NOT_OFFERED and (heli or m != "AUTOROTATE")), "telemetry": d, "home": self.home,
            "messages": self.messages[-40:], "foreign_mode": self.foreign_mode, "silent": self.silent(),
            "aim_alt": self._aim.get("alt"), "calibration": self.calibration(),
            "mission": {"n": self.mission_n, "total": self.mission_total(), "broken": self.mission_broken},
        }

    # ------------------------------------------------------------------ commands
    def _new_order(self) -> object:
        """Mode, arm, disarm, takeoff, target, mission: the newest order of the operator wins. One that takes several steps ends as soon as
        there is a newer one. (A takeoff that was still waiting for GUIDED armed the vehicle after an emergency stop.)"""
        with self._turns:
            self._order = order = object()
        return order

    def _claim(self, cmd: int) -> object:
        """The newest command of a kind counts: an older one that is still being repeated must not undo it."""
        with self._turns:
            self._newest[cmd] = turn = object()
        return turn

    def command(self, cmd: int, *params: float, timeout: float = 3.0, always: bool = False, turn: object = None, order: object = None) -> str:
        """always: also try when no heartbeat arrives. The way to the vehicle may still work, and RTL or a disarm must not wait.
        order: this is a step of it, and is not sent any more when there is a newer one."""
        v = self.v
        if not v.connected and not (always and v.target_system):
            raise VehicleError(_("Vehicle not connected"))
        p = list(params) + [0] * (7 - len(params))
        return self._answered(cmd, lambda: v.mav.command_long_send(v.target_system, v.target_component, cmd, 0, *p), timeout, turn, order)

    def _achieve(self, cmd: int, *params: float, done, always: bool, order: object = None) -> bool:
        """An answer is not enough: it can belong to the command before this one. done(): the heartbeat shows the result."""
        turn = self._claim(cmd)
        for _i in range(2):
            try:
                self.command(cmd, *params, always=always, turn=turn, order=order)
            except NoAnswer:
                if done() and self.v.connected:          # only the answer got lost
                    return True
                raise
            if self.v._wait(done, 1.5):
                return True
        return False

    def _send(self, send, order: object, cmd: int | None = None, turn: object = None) -> None:
        """Checked and sent in one step: nothing old can leave after something newer."""
        with self._turns:
            if (order and self._order is not order) or (turn and self._newest.get(cmd) is not turn):
                raise VehicleError(_("A newer command has replaced this one"))
            send()

    def _answered(self, cmd: int, send, timeout: float, turn: object = None, order: object = None) -> str:
        """Sends a command and waits for the result of the vehicle."""
        v, sent, seen = self.v, time.monotonic(), list(self.messages)
        def answered():
            return cmd in self.acks and self.acks[cmd][1] >= sent
        if cmd in REPEATABLE:              # a radio link loses packets
            turn = turn or self._claim(cmd)
            for _i in range(int(timeout / REPEAT_S)):
                self._send(send, order, cmd, turn)
                if ok := v._wait(answered, REPEAT_S):
                    break
        else:
            self._send(send, order)
            ok = v._wait(answered, timeout)
        if not ok:
            raise NoAnswer(_("Command {cmd}: no answer from the vehicle", cmd=cmd))
        result = self.acks[cmd][0]
        if result == M.MAV_RESULT_IN_PROGRESS:
            # IN_PROGRESS does not mean done: wait briefly for the final ACK of the same command (pitfall: command_ack_state_machine)
            # (compare the result, not the time: on Windows two answers within 16 ms can carry the same time stamp)
            v._wait(lambda: self.acks[cmd][0] != M.MAV_RESULT_IN_PROGRESS, timeout)
            result = self.acks[cmd][0]
            if result == M.MAV_RESULT_IN_PROGRESS:
                return "in_progress"
        if result != M.MAV_RESULT_ACCEPTED:
            name = _result_name("MAV_RESULT", result).replace("MAV_RESULT_", "")
            why = self._reason(seen)
            raise VehicleError(_("The vehicle refused ({name})", name=name) + (": " + " | ".join(why) if why else ""))
        return "ok"

    def _reason(self, seen: list[dict]) -> list[str]:
        """The texts that belong to a refusal. ArduPilot sends the answer first and the reason after it; older texts are about something else."""
        new = lambda: [m for m in self.messages if not any(m is s for s in seen)]                       # noqa: E731
        bad = lambda: [m["text"] for m in new() if m["sev"] not in (SEVERITY[5], SEVERITY[6], SEVERITY[7])]       # noqa: E731
        if self.v._wait(bad, REASON_S):
            self.v._wait(lambda: False, REASON_S / 4)              # "Arm:" is followed by one text for each reason
        return (bad() or [m["text"] for m in new() if not STARTUP.match(m["text"])])[-3:]

    def status_values(self) -> dict:
        """All numeric fields: {"ATTITUDE.roll": value, ...}"""
        with self.v._cv:
            return {f"{t}.{k}": _known(v) for t, d in sorted(self.raw.items()) for k, v in d.items()}

    def set_mode(self, name: str, order: object = None) -> None:
        """order: a step of a longer order. Without it this is an order itself."""
        v = self.v
        mapping = mavutil.mode_mapping_byname(v.mode_type) or {}
        if name not in mapping:
            raise VehicleError(_("Unknown mode: {name}", name=name))
        if order is None:
            self._new_order()
        self._modes_asked[mapping[name]] = time.monotonic()
        try:                               # (pitfall: vehicle_specific_modes_and_ack)
            changed = self._achieve(M.MAV_CMD_DO_SET_MODE, M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, mapping[name],
                                    done=lambda: self.custom_mode == mapping[name], always=name in SAFE_MODES, order=order)
        except NoAnswer:
            if not v.connected:
                raise VehicleError(_("{name} was sent, but nothing arrives from the vehicle: it may have received it or not", name=name)) from None
            raise
        if not changed:
            raise VehicleError(_("The vehicle acknowledged {name} but the mode did not change (now {mode})", name=name, mode=self.mode))

    def arm(self, arm: bool, force: bool = False, order: object = None) -> None:
        if order is None:
            self._new_order()
        if arm:
            self.command(M.MAV_CMD_COMPONENT_ARM_DISARM, 1, timeout=5, order=order)
            return
        try:
            disarmed = self._achieve(M.MAV_CMD_COMPONENT_ARM_DISARM, 0, FORCE_DISARM_MAGIC if force else 0,
                                     done=lambda: not self.v.armed, always=True, order=order)
        except NoAnswer:
            raise VehicleError(_("{name} was sent, but nothing arrives from the vehicle: it may have received it or not",
                                 name="EMERGENCY STOP" if force else "DISARM")) from None
        if not disarmed:
            raise VehicleError(_("The vehicle acknowledged the DISARM but is still ARMED"))

    def flying(self) -> bool:
        """ArduPilot reports STANDBY on the ground and ACTIVE in the air; after a failsafe the state says only that."""
        state = self.t.get("system_status")
        return self.v.armed and (state == M.MAV_STATE_ACTIVE or (state in (M.MAV_STATE_CRITICAL, M.MAV_STATE_EMERGENCY) and (self.t.get("alt") or 0) > 2))

    def takeoff(self, alt: float) -> None:
        if self.flying():          # the vehicle would refuse, but the change to GUIDED has already ended the RTL or the mission
            raise VehicleError(_("The vehicle is already flying: takeoff was not sent and the mode was not changed"))
        conn, order, was_armed = self.v.conn, self._new_order(), self.v.armed
        if self.mode != "GUIDED":
            self.set_mode("GUIDED", order=order)
        if not was_armed:
            self.arm(True, order=order)
            armed_at = time.monotonic()          # the heartbeat that says "armed" may come a second later
        else:
            armed_at = self.v.armed_since
        # ArduCopter waits 2 s after arming (ARMING_DELAY_SEC). A takeoff command in that time is acknowledged but the vehicle
        # stays on the ground with the motors idling (seen in the simulator).
        time.sleep(max(0.0, ARMING_DELAY - (time.monotonic() - armed_at)))
        self.v._same_link(conn)
        if self.mode != "GUIDED":              # the operator (or a failsafe) decided otherwise during the wait: LOITER would take off too
            raise VehicleError(_("The mode changed to {mode} meanwhile: takeoff was not sent", mode=self.mode))
        try:
            self._aimed(lambda: self.command(M.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, alt, order=order), alt=alt)
        except NoAnswer:                       # perhaps only the answer got lost, and it is leaving the ground
            raise
        except VehicleError:
            if not was_armed:
                self._stand_down(order)
            raise

    def _stand_down(self, order: object) -> None:
        """Do not leave a vehicle armed on the ground that this order has armed; in the air ArduPilot refuses this."""
        try:
            self.arm(False, order=order)
        except VehicleError:
            pass

    def goto(self, lat: float, lon: float, alt: float) -> None:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        if not v.armed or (self.t.get("system_status") == M.MAV_STATE_STANDBY and (self.t.get("alt") or 0) < 2):
            raise VehicleError(_("The vehicle is not flying: take off first"))
        order = self._new_order()
        if self.mode != "GUIDED":
            self.set_mode("GUIDED", order=order)
        # SET_POSITION_TARGET_GLOBAL_INT has no answer: a target that the vehicle refused (outside its fence) was shown as "flying to target"
        self._aimed(lambda: self.command_at(M.MAV_CMD_DO_REPOSITION, lat, lon, alt, -1, order=order), lat=lat, lon=lon, alt=alt)
        if self._speed and v.kind != "plane":              # ArduCopter forgets it with the first target after a takeoff or a mode change
            self.command(M.MAV_CMD_DO_CHANGE_SPEED, 1, self._speed, -1, order=order)

    def command_at(self, cmd: int, lat: float, lon: float, alt: float, *params: float, frame: int = M.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
                   order: object = None) -> str:
        """COMMAND_INT: for places, a COMMAND_LONG rounds them to about half a metre."""
        v = self.v
        p = list(params) + [0] * (4 - len(params))
        return self._answered(cmd, lambda: v.mav.command_int_send(v.target_system, v.target_component, frame, cmd, 0, 0, *p,
                                                                  int(round(lat * 1e7)), int(round(lon * 1e7)), alt), 3.0, order=order)

    def change_speed(self, speed: float) -> None:
        """ArduPlane: the airspeed. A ground speed would there only be the lowest one it accepts, and it would not fly slower."""
        plane = self.v.kind == "plane"
        try:
            self.command(M.MAV_CMD_DO_CHANGE_SPEED, 0 if plane else 1, speed, -1)
        except NoAnswer:
            raise
        except VehicleError:
            if not plane and self.mode not in SPEED_MODES:
                raise VehicleError(_("The vehicle flies at a given speed only in Guided and Auto, now it is in {mode}", mode=self.mode)) from None
            raise
        self._speed = speed

    def set_home_here(self) -> None:
        """In flight the altitude of home stays: with the present one all altitudes would count from up here, and "5 m" was 20 m."""
        if not self.flying():
            self.command(M.MAV_CMD_DO_SET_HOME, 1)
            return
        if not self.home or self.t.get("lat") is None:
            raise VehicleError(_("Home or the position of the vehicle is not known yet: home was not changed"))
        self.command_at(M.MAV_CMD_DO_SET_HOME, self.t["lat"], self.t["lon"], self.home["alt"], frame=M.MAV_FRAME_GLOBAL)

    def change_altitude(self, alt: float) -> None:
        """In GUIDED. The target stays, or the place where the vehicle is."""
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.mode != "GUIDED":
            raise VehicleError(_("Altitude can only be changed in Guided mode"))
        if v.kind == "plane":
            # Only the altitude: a new target, even the place where it is, makes a hovering QuadPlane fly away like an aeroplane
            order = self._new_order()
            self._aimed(lambda: self.command(M.MAV_CMD_DO_CHANGE_ALTITUDE, alt, M.MAV_FRAME_GLOBAL_RELATIVE_ALT, order=order), **{**self._aim, "alt": alt})
            return
        at = self._aim if "lat" in self._aim else self.t
        if at.get("lat") is None:
            raise VehicleError(_("Vehicle position unknown — a GPS position is needed first"))
        self.goto(at["lat"], at["lon"], alt)

    def _aimed(self, send, **aim) -> None:
        """Remembers where the operator has sent the vehicle, until it leaves GUIDED."""
        try:
            send()
        except NoAnswer:                       # perhaps only the answer got lost
            self._aim = aim
            raise
        self._aim = aim

    def start_mission(self) -> None:
        if self.mission_total() == 0:
            raise VehicleError(_("There is no mission on the vehicle: write one first"))
        self.whole_mission()
        order, was_armed = self._new_order(), self.v.armed
        if not was_armed:
            self.set_mode("GUIDED", order=order)
            self._from_the_start()
            self.arm(True, order=order)
        try:
            self.set_mode("AUTO", order=order)
        except VehicleError:
            if not was_armed:
                self._stand_down(order)
            raise
        self.command(M.MAV_CMD_MISSION_START, 0, 0, order=order)

    def _from_the_start(self) -> None:
        """After a mission that ended with a landing ArduPlane stays at that item, also when a new mission is written: started again, the
        plane was armed in AUTO without a takeoff, and a QuadPlane refused to arm ("In landing sequence"). ArduCopter begins again itself."""
        if self.v.kind == "plane" and not self._picked and self.t.get("wp_current") not in (0, 1):
            self._set_current(0)             # 0: from the beginning, jumps are counted anew

    def whole_mission(self) -> None:
        if self.mission_broken:
            raise VehicleError(_broken_text())

    def mission_total(self) -> int | None:
        """Items without home (send_mission_current); None: not known."""
        total = (self.raw.get("MISSION_CURRENT") or {}).get("total")
        return None if total is None or total == 65535 else int(total)

    # ------------------------------------------------------------------ mission protocol
    def _next(self, types: tuple[str, ...], timeout: float, mt: int = 0):
        """First message in the inbox of the wanted type and mission type (0 mission, 1 fence, 2 rally)."""
        ok = lambda m: m.get_type() in types and getattr(m, "mission_type", 0) == mt   # noqa: E731
        def ready():
            return any(ok(m) for m in self._mis.get("inbox", []))
        found = self.v._wait(ready, timeout)
        self.v._same_link(self._mis.get("conn"))         # the rest must not go to the next vehicle
        if not found:
            return None
        with self.v._cv:
            box = self._mis["inbox"]
            for i, m in enumerate(box):
                if ok(m):
                    del box[i]
                    return m

    def download_mission(self, mt: int = 0) -> dict:
        """mt: 0 mission (seq 0 = home), 1 geofence, 2 rally points."""
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        with v.exclusive() as conn:
            self._mis = {"inbox": [], "conn": conn}
            for _i in range(8):
                v.mav.mission_request_list_send(v.target_system, v.target_component, mt)
                cnt = self._next(("MISSION_COUNT",), 1, mt)
                if cnt:
                    break
            else:
                raise VehicleError(_("The mission count could not be read"))
            items = []
            for seq in range(cnt.count):
                for _i in range(10):             # a long mission over a radio that loses packets: every item has to get through
                    v.mav.mission_request_int_send(v.target_system, v.target_component, seq, mt)
                    it = self._next(("MISSION_ITEM_INT",), 1, mt)
                    if it and it.seq == seq:
                        break
                else:
                    raise VehicleError(_("Mission item {seq} could not be read", seq=seq))
                if not all(map(math.isfinite, (it.x, it.y, it.z))):
                    raise VehicleError(_("Mission item {seq} could not be read", seq=seq))
                items.append({"seq": it.seq, "command": it.command, "frame": it.frame,
                              **{f"p{n}": p if math.isfinite(p) else 0.0      # NaN: "not used"
                                 for n, p in enumerate((it.param1, it.param2, it.param3, it.param4), 1)},
                              **({"lat": it.x, "lon": it.y} if mt == 0 and it.command in safety.NUMBERS_XY else {"lat": it.x / 1e7, "lon": it.y / 1e7}),
                              "alt": it.z})
            v.mav.mission_ack_send(v.target_system, v.target_component, M.MAV_MISSION_ACCEPTED, mt)
        if mt:
            return {"items": items}
        home = items[0] if items else None
        return {"home": home, "items": items[1:]}

    def upload_mission(self, items: list[dict], mt: int = 0) -> int:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        full = _wire_items(items, mt)
        if mt == 0:                              # item 0 is home
            h = self.home or {**(full[0] if full else {"lat": 0, "lon": 0}), "alt": 0}
            full.insert(0, {"command": 16, "frame": M.MAV_FRAME_GLOBAL, "lat": h["lat"], "lon": h["lon"], "alt": h["alt"],
                            "x": int(round(h["lat"] * 1e7)), "y": int(round(h["lon"] * 1e7))})
        with v.exclusive() as conn:
            self._mis = {"inbox": [], "conn": conn}
            before = self.mission_broken
            self.mission_broken |= mt == 0           # with this message ArduPilot cuts the old mission, then it is overwritten item by item
            v.mav.mission_count_send(v.target_system, v.target_component, len(full), mt)
            sent, silent, refused = set(), 0, None
            deadline = time.monotonic() + 10 + 5 * len(full)
            while time.monotonic() < deadline and silent < 5:
                m = self._next(("MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"), 2, mt)
                if m is None:
                    if not sent and not refused:
                        v.mav.mission_count_send(v.target_system, v.target_component, len(full), mt)
                    silent += 1
                    if silent > 2 and refused:
                        self.mission_broken = self.mission_broken if sent else before
                        raise refused
                    if silent > 2 and len(sent) == len(full):      # it would ask again if something were missing: only the final answer got lost
                        break                    # the caller reads everything back and compares
                    continue
                if m.get_type() == "MISSION_ACK":
                    if m.type != M.MAV_MISSION_ACCEPTED:
                        refused = VehicleError(_("The vehicle refused {what}: {name}", what=_what(mt), name=_result_name("MAV_MISSION_RESULT", m.type)))
                        if m.type != M.MAV_MISSION_INVALID_SEQUENCE:       # this one: an item arrived twice (lossy link), the vehicle usually goes on
                            self.mission_broken = self.mission_broken if sent else before
                            raise refused
                        continue
                    if len(sent) < len(full):
                        continue                 # a late answer to something else: the vehicle does not have all items yet
                    break
                if not 0 <= m.seq < len(full):
                    continue
                silent, refused = 0, None
                sent.add(m.seq)
                it = full[m.seq]
                v.mav.mission_item_int_send(
                    v.target_system, v.target_component, m.seq, it["frame"], it["command"],
                    0, 1, float(it.get("p1", 0)), float(it.get("p2", 0)), float(it.get("p3", 0)),
                    float(it.get("p4", 0)), it["x"], it["y"], float(it.get("alt", 0)), mt)
            else:
                raise VehicleError(_("Mission upload timed out") + (": " + _broken_text() if mt == 0 else ""))
            self._mission_total(mt, len(full) - 1)
            if mt == 0:
                self._picked = self.mission_broken = False             # the item was chosen in the old mission
            return len(full) - (1 if mt == 0 else 0)

    def set_current(self, seq: int) -> None:
        """Changes the target WP of the mission (seq: 1..n, 0 = home)."""
        self._set_current(seq)
        self._picked = True
        # A copter that has flown its last item hovers in AUTO, and there the new target alone does not make it fly
        if self.v.armed and self.mode == "AUTO" and self.v.kind == "copter" and self._mission_state() in MISSION_RESTS:
            self.command(M.MAV_CMD_MISSION_START, 0, 0)
            if seq > 1 and self.v.params.get("MIS_RESTART") == 1:                # then it began with the first item
                self._set_current(seq)

    def _mission_state(self) -> int | None:
        return (self.raw.get("MISSION_CURRENT") or {}).get("mission_state")

    def _set_current(self, seq: int) -> None:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        for _i in range(3):
            v.mav.mission_set_current_send(v.target_system, v.target_component, seq)
            if v._wait(lambda: self.t.get("wp_current") == seq, 1):
                break
        else:
            raise VehicleError(_("The vehicle did not confirm WP {seq} as the target", seq=seq))

    def clear_mission(self, mt: int = 0) -> None:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        with v.exclusive() as conn:
            self._mis = {"inbox": [], "conn": conn}
            for _i in range(3):
                v.mav.mission_clear_all_send(v.target_system, v.target_component, mt)
                if m := self._next(("MISSION_ACK",), 1, mt):
                    break
            if not m:
                raise VehicleError(_("No confirmation of the deletion"))
            if m.type != M.MAV_MISSION_ACCEPTED:         # e.g. ArduPilot keeps a mission that is being flown
                raise VehicleError(_("The vehicle did not delete {what}: {name}", what=_what(mt), name=_result_name("MAV_MISSION_RESULT", m.type)))
            self._mission_total(mt, 0)
            self.mission_broken &= mt != 0

    def _mission_total(self, mt: int, n: int) -> None:
        """MISSION_CURRENT comes once a second; until then it still tells the length of the old mission."""
        if mt == 0 and "MISSION_CURRENT" in self.raw:
            self.raw["MISSION_CURRENT"] = {**self.raw["MISSION_CURRENT"], "total": n}


def _broken_text() -> str:
    return _("the last transfer of a mission stopped in the middle, the vehicle may hold a mixture of the old and the new one — write the mission again before you start it")


def _what(mt: int) -> str:
    return (_("the mission"), _("the geofence"), _("the rally points"))[mt]


FLIGHT = Flight(VEHICLE)
