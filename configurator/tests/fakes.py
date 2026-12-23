"""Fake vehicle that needs no SITL: for testing the safety decisions of the GCS backend.

Every MAVLink message sent ends up in the `sent` list; COMMAND_LONGs are answered with ACCEPTED automatically.
"""
from __future__ import annotations

import time
from contextlib import contextmanager

from pymavlink import mavutil

from app.flight import FLIGHT
from app.vehicle import VEHICLE

M = mavutil.mavlink


class FakeMav:
    def __init__(self, ack=M.MAV_RESULT_ACCEPTED):
        self.sent: list[tuple[str, tuple]] = []
        self.ack = ack

    def __getattr__(self, name):
        def send(*args, **kw):
            self.sent.append((name, args))
            if name in ("command_long_send", "command_int_send"):
                cmd = args[2 if name == "command_long_send" else 3]
                with VEHICLE._cv:
                    FLIGHT.acks[cmd] = (self.ack, time.monotonic() + 0.001)
                    if cmd == M.MAV_CMD_DO_SET_MODE and self.ack == M.MAV_RESULT_ACCEPTED:   # reflect a mode change in the heartbeat
                        FLIGHT.custom_mode = int(args[5])
                        FLIGHT.mode = (mavutil.mode_mapping_bynumber(2) or {}).get(int(args[5]), FLIGHT.mode)
                    if cmd == M.MAV_CMD_COMPONENT_ARM_DISARM and args[4] == 0 and self.ack == M.MAV_RESULT_ACCEPTED:
                        VEHICLE.armed = False
                    VEHICLE._cv.notify_all()
            if name == "mission_set_current_send":
                with VEHICLE._cv:
                    FLIGHT.t["wp_current"] = args[2]
                    VEHICLE._cv.notify_all()
            if name == "param_set_send":
                pname = args[2].decode() if isinstance(args[2], bytes) else args[2]
                with VEHICLE._cv:
                    VEHICLE.params[pname] = float(args[3])
                    VEHICLE._seq += 1
                    VEHICLE.param_seq[pname] = VEHICLE._seq
                    VEHICLE._cv.notify_all()
        return send

    def commands(self):
        return [a[2] if n == "command_long_send" else a[3] for n, a in self.sent if n in ("command_long_send", "command_int_send")]


class FakeConn:
    def __init__(self, mav):
        self.mav = mav

    def close(self):
        pass


@contextmanager
def fake_vehicle(armed=False, mode="LOITER", alt=None, params=None, ack=M.MAV_RESULT_ACCEPTED,
                 pos=(40.0, 30.0), home=(40.0, 30.0), mission_total=None, loading=False):
    """Sets up a connected fake vehicle (fresh heartbeat); restores the old state on exit."""
    saved = (VEHICLE.conn, VEHICLE.last_heartbeat, VEHICLE.armed, VEHICLE.vehicle_type, VEHICLE.params,
             VEHICLE.target_system, FLIGHT.mode, dict(FLIGHT.t), FLIGHT.acks, VEHICLE.param_count,
             VEHICLE.params_loading, FLIGHT.home, dict(FLIGHT.raw))
    mav = FakeMav(ack)
    VEHICLE.conn = FakeConn(mav)
    VEHICLE.last_heartbeat = time.monotonic() + 3600
    VEHICLE.armed = armed
    VEHICLE.vehicle_type = 2
    VEHICLE.target_system = 1
    VEHICLE.params = dict(params or {"FRAME_CLASS": 1.0, "BATT_CAPACITY": 5000.0, "WPNAV_SPEED": 500.0,
                                     "FS_GCS_ENABLE": 1.0, "SERVO1_FUNCTION": 33.0})
    VEHICLE.param_count = len(VEHICLE.params)
    VEHICLE.params_loading = loading
    FLIGHT.home = {"lat": home[0], "lon": home[1], "alt": 0} if home else None
    if pos:
        FLIGHT.t.update(lat=pos[0], lon=pos[1])
    if mission_total is not None:
        FLIGHT.raw["MISSION_CURRENT"] = {"seq": 1, "total": mission_total}
    FLIGHT.mode = mode
    FLIGHT.acks = {}
    if alt is not None:
        FLIGHT.t["alt"] = alt
    VEHICLE.url = VEHICLE.url or "fake:"
    FLIGHT._streams_for = (VEHICLE.url, VEHICLE.target_system)
    attitude_at, FLIGHT._attitude_at = FLIGHT._attitude_at, time.monotonic() + 3600      # telemetry is flowing: no new requests
    FLIGHT._asks = {}
    try:
        yield mav
    finally:
        FLIGHT._attitude_at = attitude_at
        (VEHICLE.conn, VEHICLE.last_heartbeat, VEHICLE.armed, VEHICLE.vehicle_type, VEHICLE.params,
         VEHICLE.target_system, FLIGHT.mode, t, FLIGHT.acks, VEHICLE.param_count, VEHICLE.params_loading,
         FLIGHT.home, raw) = saved
        FLIGHT.t.clear(); FLIGHT.t.update(t)
        FLIGHT.raw.clear(); FLIGHT.raw.update(raw)
