"""Shared by the test_unit_api_* files: a vehicle that answers on the MAVLink protocol level, and a clock that never waits.

Everything the server sends is packed by the real MAVLink encoder (a value that does not fit into the message raises, exactly as
on a real link) and decoded again, so the tests see what the aircraft would receive. The answers take the same way back.
The few tests at the end check the simulated vehicle itself.
"""
import os
import time as real_time
from types import SimpleNamespace

os.environ.setdefault("MAVLINK20", "1")          # before the first import of pymavlink, or it loads the MAVLink 1 messages

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.link import SOURCE_COMPONENT
from app import flight, logs, main, vehicle  # noqa: E402
from app.flight import FLIGHT  # noqa: E402
from app.logs import LOGS  # noqa: E402
from app.simulator import SIM  # noqa: E402
from app.telemetry import REPLAY  # noqa: E402
from app.vehicle import VEHICLE, mavutil  # noqa: E402

M = mavutil.mavlink
H = {"X-GCS-Request": "1"}
A, B, C = "browser-a-0123456789", "browser-b-0123456789", "browser-c-0123456789"
MODES = mavutil.mode_mapping_byname(2)
HOME = (40.0, 30.0)
PARAMS = {"FRAME_CLASS": 1.0, "BATT_CAPACITY": 5000.0, "WPNAV_SPEED": 500.0, "FS_GCS_ENABLE": 1.0, "SERVO1_FUNCTION": 33.0,
          "SERVO9_FUNCTION": 0.0, "SYSID_MYGCS": 254.0}
assert M.WIRE_PROTOCOL_VERSION == "2.0", "a test module imported pymavlink before the application (MAVLINK20 was not set yet)"


class FakeTime:
    """Stands in for the time module inside the application: waiting only moves the hands."""

    def __init__(self):
        self.now = 50_000.0
        self.slept = []

    def monotonic(self):
        return self.now

    def time(self):
        return 1_700_000_000.0 + self.now

    def sleep(self, s):
        assert s >= 0
        self.slept.append(s)
        self.now += s

    def __getattr__(self, name):
        return getattr(real_time, name)


class WireVehicle:
    """An ArduCopter as seen from the link. `sent` holds the decoded messages it received from us."""

    def __init__(self, clock, params=None, mode="LOITER", armed=False, type_=2):
        self.clock = clock
        self.sent: list = []
        self.params = dict(PARAMS if params is None else params)
        self.mode, self.armed, self.type = MODES[mode], armed, type_
        self.missions = {0: [], 1: [], 2: []}
        self.logs: list[tuple[int, int]] = []
        self.results: dict[int, int | None] = {}       # command -> MAV_RESULT, None = no answer
        self.silent: set[str] = set()                  # message types that are ignored
        self.mission_result = M.MAV_MISSION_ACCEPTED
        self.store = lambda mt, items: items           # how the vehicle stores an uploaded list
        self.take_param = lambda name, value: value    # what the vehicle makes of a written value
        self.obey_mode = True
        self.flying = False
        self.on_message = None
        self._up = None
        self._rx = M.MAVLink(None)
        self._tx = M.MAVLink(self, srcSystem=254, srcComponent=SOURCE_COMPONENT)       # our side: the real encoder
        self._own = M.MAVLink(None, srcSystem=1, srcComponent=1)
        self.signing = self._tx.signing

    # ---- our side of the link (VEHICLE.conn.mav)
    def __getattr__(self, name):
        if not name.endswith("_send"):
            raise AttributeError(name)
        return getattr(self._tx, name)

    def write(self, data):
        for msg in self._rx.parse_buffer(bytearray(data)) or []:
            self.sent.append(msg)
            if self.on_message:
                self.on_message(msg)
            if msg.get_type() not in self.silent:
                getattr(self, "_" + msg.get_type().lower(), lambda m: None)(msg)

    # ---- the vehicle's side
    def reply(self, name, *args):
        raw = getattr(self._own, name + "_encode")(*args).pack(self._own)
        VEHICLE._handle(M.MAVLink(None).decode(bytearray(raw)))

    def beat(self):
        base = M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | (M.MAV_MODE_FLAG_SAFETY_ARMED if self.armed else 0)
        self.reply("heartbeat", self.type, M.MAV_AUTOPILOT_ARDUPILOTMEGA, base, self.mode, 4 if self.flying else 3)

    def position(self, lat=HOME[0], lon=HOME[1], alt=0.0):
        self.reply("global_position_int", 1000, round(lat * 1e7), round(lon * 1e7), round((938 + alt) * 1000), round(alt * 1000), 0, 0, 0, 0)

    def home(self, lat=HOME[0], lon=HOME[1]):
        self.reply("home_position", round(lat * 1e7), round(lon * 1e7), 938_000, 0, 0, 0, [1, 0, 0, 0], 0, 0, 0)

    def _command_long(self, m):
        result = self.results.get(m.command, M.MAV_RESULT_ACCEPTED)
        if result is None:
            return
        if result == M.MAV_RESULT_ACCEPTED:
            if m.command == M.MAV_CMD_DO_SET_MODE and self.obey_mode:
                self.mode = int(m.param2)
            if m.command == M.MAV_CMD_COMPONENT_ARM_DISARM:
                self.armed = m.param1 == 1
            self.beat()
        self.reply("command_ack", m.command, result)

    def _command_int(self, m):
        result = self.results.get(m.command, M.MAV_RESULT_ACCEPTED)
        if result is not None:
            self.reply("command_ack", m.command, result)

    def _param(self, name):
        self.reply("param_value", name.encode(), self.params[name], M.MAV_PARAM_TYPE_REAL32, len(self.params), list(self.params).index(name))

    def _param_request_list(self, _m):
        for name in list(self.params):
            self._param(name)

    def _param_set(self, m):
        if m.param_id in self.params:
            self.params[m.param_id] = self.take_param(m.param_id, m.param_value)
            self._param(m.param_id)

    def _mission_count(self, m):
        self._up = (m.mission_type, m.count, [])
        if m.count:
            self.reply("mission_request_int", 254, SOURCE_COMPONENT, 0, m.mission_type)

    def _mission_item_int(self, m):
        mt, count, items = self._up
        assert m.seq == len(items) and m.mission_type == mt
        items.append(m)
        if len(items) < count:
            self.reply("mission_request_int", 254, SOURCE_COMPONENT, len(items), mt)
            return
        if self.mission_result == M.MAV_MISSION_ACCEPTED:
            self.missions[mt] = self.store(mt, items)
        self.reply("mission_ack", 254, SOURCE_COMPONENT, self.mission_result, mt)

    def _mission_request_list(self, m):
        self.reply("mission_count", 254, SOURCE_COMPONENT, len(self.missions[m.mission_type]), m.mission_type)

    def _mission_request_int(self, m):
        i = self.missions[m.mission_type][m.seq]
        self.reply("mission_item_int", 254, SOURCE_COMPONENT, m.seq, i.frame, i.command, 0, 1, i.param1, i.param2, i.param3, i.param4, i.x, i.y, i.z, m.mission_type)

    def _mission_clear_all(self, m):
        self.missions[m.mission_type] = []
        self.reply("mission_ack", 254, SOURCE_COMPONENT, 0, m.mission_type)

    def _mission_set_current(self, m):
        self.reply("mission_current", m.seq)

    def _log_request_list(self, _m):
        if not self.logs:
            self.reply("log_entry", 0, 0, 0, 0, 0)
        for i, size in self.logs:
            self.reply("log_entry", i, len(self.logs), self.logs[-1][0], 0, size)

    def _log_erase(self, _m):
        self.logs = []

    # ---- questions of the tests
    def got(self, *types):
        return [m for m in self.sent if m.get_type() in types]

    def commands(self, cmd=None):
        return [m for m in self.got("COMMAND_LONG") if cmd is None or m.command == cmd]


def args(m):
    """The seven parameters of a COMMAND_LONG."""
    return [getattr(m, f"param{i}") for i in range(1, 8)]


def item(command=16, lat=40.001, lon=30.001, alt=20, **kw):
    return {"command": command, "lat": lat, "lon": lon, "alt": alt, **kw}


def seen(mode=None, age=100, client=None, **extra):
    h = {**H, "X-GCS-Seen-Mode": str(FLIGHT.mode) if mode is None else mode, "X-GCS-Seen-Age-Ms": str(age), **extra}
    if client:
        h["X-GCS-Client"] = client
    return h


def browser(**kw):
    """Server errors come back as a 500 answer, as in a browser."""
    return TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), raise_server_exceptions=False, **kw)


def post(c, path, body=None, headers=None):
    return c.post(path, json={} if body is None else body, headers=headers or seen())


def need_confirm(r):
    return r.status_code == 409 and r.json()["detail"]["need_confirm"] is True


def refusal(r, code):
    """A safety refusal that no confirmation can override."""
    return r.status_code == code and r.json()["detail"]["need_confirm"] is False and bool(r.json()["detail"]["msg"])


def _wipe():
    REPLAY.stop()
    VEHICLE.conn = None
    VEHICLE.reset_state()
    VEHICLE.jobs.clear()
    FLIGHT.reset()
    LOGS.entries, LOGS.jobs, LOGS._dl = {}, {}, None
    LOGS._cancel.clear()


@pytest.fixture
def client():
    return browser()


@pytest.fixture
def clock(monkeypatch):
    c = FakeTime()
    for mod in (flight, vehicle, logs, main):
        monkeypatch.setattr(mod, "time", c)

    def wait(predicate, timeout):
        if not predicate():
            c.now += timeout
        return bool(predicate())
    monkeypatch.setattr(VEHICLE, "_wait", wait)
    return c


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    """No vehicle, no simulator, all folders temporary; afterwards the globals are as they were."""
    url = VEHICLE.url
    _wipe()
    VEHICLE.url = None
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    for module in (vehicle, main):
        monkeypatch.setattr(module, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(vehicle, "start_thread", lambda fn, *a: fn(*a))          # bulk writes finish before the answer
    assert SIM.phase == "off" and SIM.proc is None
    yield
    _wipe()
    VEHICLE.url = url


@pytest.fixture
def connect(clock):
    """connect(...) -> WireVehicle with a fresh heartbeat, all parameters loaded, a position and a home."""
    def go(pos=HOME, home=HOME, load=True, alt=0.0, **kw):
        v = WireVehicle(clock, **kw)
        VEHICLE.conn = SimpleNamespace(mav=v, close=lambda: None)
        VEHICLE.url = "fake:"
        v.beat()
        VEHICLE.fw_version = "4.6.3"
        if load:
            v._param_request_list(None)
        if pos:
            v.position(*pos, alt)
        if home:
            v.home(*home)
        FLIGHT._streams_for, FLIGHT._attitude_at = ("fake:", 1), clock.now + 1e6        # telemetry is flowing
        assert VEHICLE.connected and FLIGHT.mode == mavutil.mode_mapping_bynumber(v.type)[v.mode] and v.sent == []
        return v
    return go


# ------------------------------------------------------------------ the simulated vehicle itself
def test_wire_vehicle_refuses_what_mavlink_cannot_carry(connect):
    import struct
    v = connect()
    with pytest.raises((struct.error, OverflowError)):
        VEHICLE.conn.mav.command_long_send(1, 1, 178, 0, 1e300, 0, 0, 0, 0, 0, 0)
    with pytest.raises(struct.error):
        VEHICLE.conn.mav.mission_set_current_send(1, 1, 70000)
    assert v.sent == []


def test_wire_vehicle_answers(connect):
    v = connect(mode="LOITER")
    VEHICLE.conn.mav.command_long_send(1, 1, 176, 0, 1, MODES["RTL"], 0, 0, 0, 0, 0)
    assert FLIGHT.mode == "RTL" and FLIGHT.acks[176][0] == 0 and len(v.sent) == 1
    assert VEHICLE.params == PARAMS and VEHICLE.param_count == len(PARAMS)
    assert (FLIGHT.t["lat"], FLIGHT.t["lon"]) == HOME and FLIGHT.home["lat"] == HOME[0]
