"""Flight data + commands + mission protocol — for the web GCS screen.

Messages from the Vehicle reader thread are processed in `handle` (under the Vehicle._cv lock).
"""
from __future__ import annotations

import math
import time

from pymavlink import mavutil

from .settings import SETTINGS
from .vehicle import clean_text, SOURCE_COMPONENT, SOURCE_SYSTEM, VEHICLE, Vehicle, VehicleError
from .i18n import N_, _

M = mavutil.mavlink

ARMING_DELAY = 2.3
STREAM_TIMEOUT = 3.0
# Mission commands offered in the UI (ArduCopter): id -> (name, {param: label}, uses a position)
MISSION_COMMANDS = {
    16: ("WAYPOINT", {"p1": N_("Hold (s)"), "p4": "Yaw (°)"}, True),
    82: ("SPLINE_WAYPOINT", {"p1": N_("Hold (s)")}, True),
    22: ("TAKEOFF", {}, True),
    17: ("LOITER_UNLIM", {}, True),
    18: ("LOITER_TURNS", {"p1": N_("Turns"), "p3": N_("Radius (m)")}, True),
    19: ("LOITER_TIME", {"p1": N_("Time (s)")}, True),
    31: ("LOITER_TO_ALT", {}, True),
    20: ("RETURN_TO_LAUNCH", {}, False),
    21: ("LAND", {}, True),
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
    201: ("DO_SET_ROI", {}, True),
    197: ("DO_SET_ROI_NONE", {}, False),
    203: ("DO_DIGICAM_CONTROL", {}, False),
    206: ("DO_SET_CAM_TRIGG_DIST", {"p1": N_("Distance (m)"), "p3": N_("Trigger now=1")}, False),
    205: ("DO_MOUNT_CONTROL", {"p1": "Pitch (°)", "p2": "Roll (°)", "p3": "Yaw (°)"}, False),
    211: ("DO_GRIPPER", {"p1": N_("Gripper no"), "p2": N_("0=release 1=grab")}, False),
    215: ("DO_SET_RESUME_REPEAT_DIST", {"p1": N_("Distance (m)")}, False),
}
PLANE_TYPES = (1, 19, 20, 21, 22, 23, 24, 25)          # fixed wing and VTOL: ArduPlane
NAV_WITHOUT_POS = {k for k, v in MISSION_COMMANDS.items() if not v[2]}
# The _INT names of the altitude frames; a mission item always has integer coordinates (0 sea level, 3 above home, 10 above terrain)
MISSION_FRAMES = {0: 0, 3: 3, 10: 10, 5: 0, 6: 3, 11: 10}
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
        no_pos = 0 if mt == 0 and (cmd in NAV_WITHOUT_POS or cmd == M.MAV_CMD_NAV_TAKEOFF) else None
        lat, lon = _number(it, "lat", i, no_pos), _number(it, "lon", i, no_pos)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise VehicleError(_("Item {i}: coordinate out of range ({lat}, {lon})", i=i, lat=lat, lon=lon))
        if mt == 0:
            frame = MISSION_FRAMES.get(_number(it, "frame", i, M.MAV_FRAME_GLOBAL_RELATIVE_ALT))
            if frame is None:
                raise VehicleError(_("Item {i}: unknown altitude reference (frame {frame})", i=i, frame=it["frame"]))
        else:   # fence: global (no altitude); rally: altitude relative to home
            frame = M.MAV_FRAME_GLOBAL if mt == 1 else M.MAV_FRAME_GLOBAL_RELATIVE_ALT
        out.append({"command": int(cmd), "frame": frame, "lat": lat, "lon": lon,
                    **{k: float(_number(it, k, i, 0)) for k in ("p1", "p2", "p3", "p4", "alt")}})
    return out


class Flight:
    def __init__(self, vehicle: Vehicle) -> None:
        self.v = vehicle
        vehicle.hooks.append(self.handle)
        getattr(vehicle, "reboot_hooks", []).append(self.forget_boot)
        self.reset()

    def reset(self) -> None:
        self.t: dict = {}            # latest telemetry
        self.raw: dict[str, dict] = {}   # latest state of every message type (for the Status / Graph panels)
        self.home: dict | None = None
        self.messages: list[dict] = []
        self.acks: dict[int, tuple[int, float]] = {}
        self.mode = None
        self.custom_mode = None
        self._mis: dict = {}
        self._streams_for = None
        self._attitude_at = self._asked_at = 0.0
        self._boot_ms = 0
        self.last_mission: dict | None = None      # what observers see; downloading again would transmit

    def forget_boot(self) -> None:
        """The vehicle restarted: it has forgotten the stream requests, and home may be somewhere else when it is set again."""
        self.home = self.last_mission = self._streams_for = None

    # ------------------------------------------------------------------ telemetry
    def handle(self, msg) -> None:
        t = msg.get_type()
        if t not in ("PARAM_VALUE", "BAD_DATA", "FILE_TRANSFER_PROTOCOL", "LOG_DATA", "LOG_ENTRY") and not t.startswith("MISSION_ITEM"):
            d = msg.to_dict()
            d.pop("mavpackettype", None)
            self.raw[t] = {k: v for k, v in d.items() if isinstance(v, (int, float))}
        d = self.t
        now = getattr(msg, "_timestamp", None) or time.time()      # the recorded time during a replay
        if t == "HEARTBEAT":
            if msg.autopilot != M.MAV_AUTOPILOT_ARDUPILOTMEGA:
                return
            self.custom_mode = msg.custom_mode
            self.mode = (mavutil.mode_mapping_bynumber(msg.type) or {}).get(msg.custom_mode, str(msg.custom_mode))
            d["system_status"] = msg.system_status
        elif t == "ATTITUDE":
            self._attitude_at = time.monotonic()
            wrapped = (msg.time_boot_ms - self._boot_ms) % 2**32 < 600_000         # after 49.7 days the counter goes on at 0
            if msg.time_boot_ms + 5000 < self._boot_ms and not wrapped:
                self.forget_boot()                     # the clock of the vehicle started again
            self._boot_ms = msg.time_boot_ms
            d.update(roll=math.degrees(msg.roll), pitch=math.degrees(msg.pitch), yaw=math.degrees(msg.yaw) % 360,
                     att_time=now)
        elif t == "GLOBAL_POSITION_INT":
            d.update(lat=msg.lat / 1e7, lon=msg.lon / 1e7, alt=msg.relative_alt / 1000, alt_amsl=msg.alt / 1000,
                     vz=-msg.vz / 100, pos_time=now)
            if msg.hdg != 65535:
                d["heading"] = msg.hdg / 100
        elif t == "VFR_HUD":
            d.update(groundspeed=msg.groundspeed, airspeed=msg.airspeed, climb=msg.climb,
                     throttle=msg.throttle, heading=msg.heading)
        elif t == "SYS_STATUS":
            d.update(voltage=msg.voltage_battery / 1000 if msg.voltage_battery != 65535 else None,
                     current=msg.current_battery / 100 if msg.current_battery >= 0 else None,
                     battery=msg.battery_remaining if msg.battery_remaining >= 0 else None,
                     batt_time=now)
        elif t == "GPS_RAW_INT":
            d.update(fix=msg.fix_type, sats=msg.satellites_visible if msg.satellites_visible != 255 else None,
                     hdop=msg.eph / 100 if msg.eph != 65535 else None)
        elif t == "NAV_CONTROLLER_OUTPUT":
            d.update(wp_dist=msg.wp_dist, target_bearing=msg.target_bearing)
        elif t == "MISSION_CURRENT":
            d["wp_current"] = msg.seq
        elif t == "HOME_POSITION":
            self.home = {"lat": msg.latitude / 1e7, "lon": msg.longitude / 1e7, "alt": msg.altitude / 1000}
        elif t == "EKF_STATUS_REPORT":
            d["ekf_ok"] = (bool(msg.flags & M.EKF_POS_HORIZ_ABS) and not msg.flags & M.EKF_GPS_GLITCHING
                           and msg.velocity_variance < 1 and msg.pos_horiz_variance < 1)
        elif t == "RC_CHANNELS":
            d["rssi"] = msg.rssi if msg.rssi != 255 else None
        elif t == "STATUSTEXT":
            text = clean_text(msg.text)
            self.messages.append({"t": now, "sev": SEVERITY[min(msg.severity, 7)], "text": text})
            del self.messages[:-200]
        elif t == "COMMAND_ACK":
            # only the autopilot's answer to us: a gimbal answers too, and other ground stations get answers on the same link
            if (msg.get_srcComponent() not in (0, self.v.target_component or M.MAV_COMP_ID_AUTOPILOT1)
                    or msg.target_system not in (0, SOURCE_SYSTEM) or msg.target_component not in (0, SOURCE_COMPONENT)):
                return
            self.acks[msg.command] = (msg.result, time.monotonic())   # not affected by system clock jumps
        elif t in ("MISSION_COUNT", "MISSION_ITEM_INT", "MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"):
            if getattr(msg, "target_system", SOURCE_SYSTEM) == SOURCE_SYSTEM:   # ignore QGC's mission traffic
                self._mis.setdefault("inbox", []).append(msg)

    def ensure_streams(self) -> None:
        """Requests the telemetry streams: once per connection, and again when they have stopped or the vehicle has restarted.
        (After a reboot the vehicle forgets the request and the display would freeze on the last values.)"""
        v, now = self.v, time.monotonic()
        if not v.connected:
            return
        flowing = now - max(self._attitude_at, self._asked_at) < STREAM_TIMEOUT
        if self._streams_for == (v.url, v.target_system) and flowing:
            return
        self._streams_for, self._asked_at = (v.url, v.target_system), now
        for msg_id, hz in ((M.MAVLINK_MSG_ID_ATTITUDE, 15), (M.MAVLINK_MSG_ID_GLOBAL_POSITION_INT, 5),
                           (M.MAVLINK_MSG_ID_VFR_HUD, 4), (M.MAVLINK_MSG_ID_SYS_STATUS, 2),
                           (M.MAVLINK_MSG_ID_GPS_RAW_INT, 2), (M.MAVLINK_MSG_ID_NAV_CONTROLLER_OUTPUT, 2),
                           (M.MAVLINK_MSG_ID_MISSION_CURRENT, 1), (M.MAVLINK_MSG_ID_EKF_STATUS_REPORT, 1),
                           (M.MAVLINK_MSG_ID_RC_CHANNELS, 5), (M.MAVLINK_MSG_ID_HOME_POSITION, 0.5),
                           (M.MAVLINK_MSG_ID_SERVO_OUTPUT_RAW, 2), (M.MAVLINK_MSG_ID_VIBRATION, 2),
                           (M.MAVLINK_MSG_ID_BATTERY_STATUS, 1), (M.MAVLINK_MSG_ID_SYSTEM_TIME, 1),
                           (M.MAVLINK_MSG_ID_SCALED_PRESSURE, 1), (M.MAVLINK_MSG_ID_RAW_IMU, 2),
                           (M.MAVLINK_MSG_ID_LOCAL_POSITION_NED, 4), (M.MAVLINK_MSG_ID_POWER_STATUS, 1),
                           (M.MAVLINK_MSG_ID_SYS_STATUS, 2),
                           *(((M.MAVLINK_MSG_ID_ADSB_VEHICLE, 5),) if SETTINGS.get("adsb") else ())):
            v.conn.mav.command_long_send(v.target_system, v.target_component, M.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                                         msg_id, int(1e6 / hz), 0, 0, 0, 0, 0)

    def state(self, request_streams: bool = True) -> dict:
        if request_streams:
            self.ensure_streams()
        v = self.v
        modes = mavutil.mode_mapping_bynumber(v.vehicle_type or 2) or {}
        d = {k: _known(x) for k, x in self.t.items()}
        if self.home and d.get("lat") is not None:
            d["home_dist"] = _distance(self.home["lat"], self.home["lon"], d["lat"], d["lon"])
        return {
            "connected": v.connected, "armed": v.armed, "mode": self.mode, "firmware": v.fw_version,
            "modes": sorted(modes.values()), "telemetry": d, "home": self.home,
            "messages": self.messages[-40:],
        }

    # ------------------------------------------------------------------ commands
    def command(self, cmd: int, *params: float, timeout: float = 3.0) -> str:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        p = list(params) + [0] * (7 - len(params))
        return self._answered(cmd, lambda: v.conn.mav.command_long_send(v.target_system, v.target_component, cmd, 0, *p), timeout)

    def _answered(self, cmd: int, send, timeout: float) -> str:
        """Sends a command and waits for the result of the vehicle."""
        v, sent = self.v, time.monotonic()
        send()
        ok = v._wait(lambda: cmd in self.acks and self.acks[cmd][1] >= sent, timeout)
        if not ok:
            raise VehicleError(_("Command {cmd}: no answer from the vehicle", cmd=cmd))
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
            last = [m["text"] for m in self.messages[-3:] if time.time() - m["t"] < 3]
            raise VehicleError(_("The vehicle refused ({name})", name=name) + (": " + " | ".join(last) if last else ""))
        return "ok"

    def status_values(self) -> dict:
        """All numeric fields: {"ATTITUDE.roll": value, ...}"""
        with self.v._cv:
            return {f"{t}.{k}": _known(v) for t, d in sorted(self.raw.items()) for k, v in d.items()}

    def set_mode(self, name: str) -> None:
        v = self.v
        mapping = mavutil.mode_mapping_byname(v.vehicle_type or 2) or {}
        if name not in mapping:
            raise VehicleError(_("Unknown mode: {name}", name=name))
        self.command(M.MAV_CMD_DO_SET_MODE, M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, mapping[name])
        # an ACK is not enough: see the mode really change in HEARTBEAT (pitfall: vehicle_specific_modes_and_ack)
        if not v._wait(lambda: self.custom_mode == mapping[name], 3):
            raise VehicleError(_("The vehicle acknowledged {name} but the mode did not change (now {mode})", name=name, mode=self.mode))

    def arm(self, arm: bool) -> None:
        self.command(M.MAV_CMD_COMPONENT_ARM_DISARM, 1 if arm else 0, timeout=5)

    def flying(self) -> bool:
        """ArduPilot reports STANDBY on the ground and ACTIVE in the air; after a failsafe the state says only that."""
        state = self.t.get("system_status")
        return self.v.armed and (state == M.MAV_STATE_ACTIVE or (state in (M.MAV_STATE_CRITICAL, M.MAV_STATE_EMERGENCY) and (self.t.get("alt") or 0) > 2))

    def takeoff(self, alt: float) -> None:
        if self.flying():          # the vehicle would refuse, but the change to GUIDED has already ended the RTL or the mission
            raise VehicleError(_("The vehicle is already flying: takeoff was not sent and the mode was not changed"))
        if self.mode != "GUIDED":
            self.set_mode("GUIDED")
        if not self.v.armed:
            self.arm(True)
            armed_at = time.monotonic()          # the heartbeat that says "armed" may come a second later
        else:
            armed_at = self.v.armed_since
        # ArduCopter waits 2 s after arming (ARMING_DELAY_SEC). A takeoff command in that time is acknowledged but the vehicle
        # stays on the ground with the motors idling (seen in the simulator).
        time.sleep(max(0.0, ARMING_DELAY - (time.monotonic() - armed_at)))
        self.command(M.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, alt)

    def goto(self, lat: float, lon: float, alt: float) -> None:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.mode != "GUIDED":
            self.set_mode("GUIDED")
        if v.vehicle_type in PLANE_TYPES:
            # ArduPlane takes only the altitude of SET_POSITION_TARGET_GLOBAL_INT and would not fly to the target
            self._answered(M.MAV_CMD_DO_REPOSITION, lambda: v.conn.mav.command_int_send(
                v.target_system, v.target_component, M.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT, M.MAV_CMD_DO_REPOSITION, 0, 0,
                -1, 0, 0, 0, int(round(lat * 1e7)), int(round(lon * 1e7)), alt), 3.0)
            return
        v.conn.mav.set_position_target_global_int_send(
            0, v.target_system, v.target_component, M.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            0b110111111000, int(lat * 1e7), int(lon * 1e7), alt, 0, 0, 0, 0, 0, 0, 0, 0)

    def start_mission(self) -> None:
        if (self.raw.get("MISSION_CURRENT") or {}).get("total") == 0:
            raise VehicleError(_("There is no mission on the vehicle: write one first"))
        if not self.v.armed:
            self.set_mode("GUIDED")
            self.arm(True)
            try:
                self.set_mode("AUTO")
            except VehicleError:           # do not leave it armed on the ground; in the air ArduPilot refuses this
                try:
                    self.arm(False)
                except VehicleError:
                    pass
                raise
        else:
            self.set_mode("AUTO")
        self.command(M.MAV_CMD_MISSION_START, 0, 0)

    # ------------------------------------------------------------------ mission protocol
    def _next(self, types: tuple[str, ...], timeout: float, mt: int = 0):
        """First message in the inbox of the wanted type and mission type (0 mission, 1 fence, 2 rally)."""
        ok = lambda m: m.get_type() in types and getattr(m, "mission_type", 0) == mt   # noqa: E731
        def ready():
            return any(ok(m) for m in self._mis.get("inbox", []))
        if not self.v._wait(ready, timeout):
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
        with v._op_lock:
            self._mis["inbox"] = []
            for _i in range(3):
                v.conn.mav.mission_request_list_send(v.target_system, v.target_component, mt)
                cnt = self._next(("MISSION_COUNT",), 2, mt)
                if cnt:
                    break
            else:
                raise VehicleError(_("The mission count could not be read"))
            items = []
            for seq in range(cnt.count):
                for _i in range(4):
                    v.conn.mav.mission_request_int_send(v.target_system, v.target_component, seq, mt)
                    it = self._next(("MISSION_ITEM_INT",), 1.5, mt)
                    if it and it.seq == seq:
                        break
                else:
                    raise VehicleError(_("Mission item {seq} could not be read", seq=seq))
                items.append({"seq": it.seq, "command": it.command, "frame": it.frame,
                              "p1": it.param1, "p2": it.param2, "p3": it.param3, "p4": it.param4,
                              "lat": it.x / 1e7, "lon": it.y / 1e7, "alt": it.z})
            v.conn.mav.mission_ack_send(v.target_system, v.target_component, M.MAV_MISSION_ACCEPTED, mt)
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
            full.insert(0, {"command": 16, "frame": M.MAV_FRAME_GLOBAL, "lat": h["lat"], "lon": h["lon"], "alt": h["alt"]})
        with v._op_lock:
            self._mis["inbox"] = []
            v.conn.mav.mission_count_send(v.target_system, v.target_component, len(full), mt)
            sent = set()
            deadline = time.monotonic() + 10 + len(full)
            while time.monotonic() < deadline:
                m = self._next(("MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"), 2, mt)
                if m is None:
                    if not sent:
                        v.conn.mav.mission_count_send(v.target_system, v.target_component, len(full), mt)
                    continue
                if m.get_type() == "MISSION_ACK":
                    if m.type != M.MAV_MISSION_ACCEPTED:
                        raise VehicleError(_("The vehicle refused {what}: {name}", what=_what(mt), name=_result_name("MAV_MISSION_RESULT", m.type)))
                    if len(sent) < len(full):
                        continue                 # a late answer to something else: the vehicle does not have all items yet
                    self._mission_total(mt, len(full) - 1)
                    return len(full) - (1 if mt == 0 else 0)
                if not 0 <= m.seq < len(full):
                    continue
                sent.add(m.seq)
                it = full[m.seq]
                v.conn.mav.mission_item_int_send(
                    v.target_system, v.target_component, m.seq, it["frame"], it["command"],
                    0, 1, float(it.get("p1", 0)), float(it.get("p2", 0)), float(it.get("p3", 0)),
                    float(it.get("p4", 0)), int(round(it["lat"] * 1e7)), int(round(it["lon"] * 1e7)), float(it.get("alt", 0)), mt)
            raise VehicleError(_("Mission upload timed out"))

    def set_current(self, seq: int) -> None:
        """Changes the target WP of the mission (seq: 1..n, 0 = home)."""
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        v.conn.mav.mission_set_current_send(v.target_system, v.target_component, seq)
        if not v._wait(lambda: self.t.get("wp_current") == seq, 3):
            raise VehicleError(_("The vehicle did not confirm WP {seq} as the target", seq=seq))

    def clear_mission(self, mt: int = 0) -> None:
        v = self.v
        if not v.connected:
            raise VehicleError(_("Vehicle not connected"))
        with v._op_lock:
            self._mis["inbox"] = []
            v.conn.mav.mission_clear_all_send(v.target_system, v.target_component, mt)
            m = self._next(("MISSION_ACK",), 3, mt)
            if not m:
                raise VehicleError(_("No confirmation of the deletion"))
            if m.type != M.MAV_MISSION_ACCEPTED:         # e.g. ArduPilot keeps a mission that is being flown
                raise VehicleError(_("The vehicle did not delete {what}: {name}", what=_what(mt), name=_result_name("MAV_MISSION_RESULT", m.type)))
            self._mission_total(mt, 0)

    def _mission_total(self, mt: int, n: int) -> None:
        """MISSION_CURRENT comes once a second; until then it still tells the length of the old mission."""
        if mt == 0 and "MISSION_CURRENT" in self.raw:
            self.raw["MISSION_CURRENT"] = {**self.raw["MISSION_CURRENT"], "total": n}


def _what(mt: int) -> str:
    return (_("the mission"), _("the geofence"), _("the rally points"))[mt]


def _distance(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


FLIGHT = Flight(VEHICLE)
