"""Test rig of the test_unit_flight_* files: a real Vehicle + Flight pair on a simulated clock and a simulated link.

Everything passes the real MAVLink encoder and decoder in both directions, so wrong units, swapped fields and values that do
not fit the wire format are seen. Waiting costs no time: it moves the simulated clock to the next event.
"""
from __future__ import annotations

import heapq
import threading
import time
from types import SimpleNamespace

from app.link import SOURCE_COMPONENT
from app.vehicle import Vehicle              # first: it selects MAVLink 2 before pymavlink is loaded
from app.flight import Flight, M  # isort: skip

assert M.WIRE_PROTOCOL_VERSION == "2.0", "pymavlink was imported before app: mission types and signing do not exist in MAVLink 1"
GCS = 254                    # our own MAVLink system id
LATENCY = 0.01
WALL = 1_700_000_000.0       # simulated time.time() at the start


class SimCondition(threading.Condition):
    """Condition whose wait() runs the simulated world instead of sleeping."""

    def __init__(self, rig):
        super().__init__()
        self.rig = rig

    def wait(self, timeout=None):
        self.rig.run_until(self.rig.now + timeout, first_only=True)
        return True


class Wire:
    """The file object behind the MAVLink encoder of the GCS."""

    def __init__(self, rig):
        self.rig = rig
        self.parser = M.MAVLink(None)

    def write(self, buf):
        for m in self.parser.parse_buffer(bytes(buf)) or []:
            self.rig.sent.append(m)
            self.rig.sent_at.append(self.rig.now)
            self.rig.on_send(m)


class Rig:
    def __init__(self, monkeypatch, vtype=M.MAV_TYPE_QUADROTOR):
        self.now = 1000.0
        self.wall_offset = WALL - self.now
        self.sent: list = []
        self.sent_at: list[float] = []
        self.on_send = lambda m: None
        self.slept: list[float] = []
        self._events: list = []
        self._n = 0
        self._tx: dict = {}
        self._rx = M.MAVLink(None)
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "time", lambda: self.now + self.wall_offset)
        monkeypatch.setattr(time, "sleep", self._sleep)
        self.v = Vehicle()
        self.v._cv = SimCondition(self)
        self.v.conn = SimpleNamespace(mav=M.MAVLink(Wire(self), srcSystem=GCS, srcComponent=SOURCE_COMPONENT))
        self.v.url = "sim:"
        self.v.target_system, self.v.target_component, self.v.vehicle_type = 1, 1, vtype
        self.v.last_heartbeat = self.now + 1e6
        self.f = Flight(self.v)

    # ---- the world
    def _sleep(self, s):
        self.slept.append(s)
        self.run_until(self.now + s)

    def run_until(self, end, first_only=False):
        while self._events and self._events[0][0] <= end:
            at, _n, fn = heapq.heappop(self._events)
            self.now = max(self.now, at)
            fn()
            if first_only:
                return
        self.now = max(self.now, end)

    def later(self, delay, fn):
        self._n += 1
        heapq.heappush(self._events, (self.now + delay, self._n, fn))

    # ---- the vehicle speaks
    def feed(self, name, *, sys=1, comp=1, **fields):
        """Delivers one message now. Fields that are not named are 0."""
        cls = getattr(M, f"MAVLink_{name.lower()}_message")
        args = []
        for fname, ftype, length in zip(cls.fieldnames, cls.fieldtypes, _lengths(cls)):
            default = b"" if ftype == "char" else [0] * length if length else 0
            args.append(fields.pop(fname, default))
        assert not fields, f"{name} has no field {sorted(fields)}"
        tx = self._tx.setdefault((sys, comp), M.MAVLink(None, srcSystem=sys, srcComponent=comp))
        msgs = self._rx.parse_buffer(cls(*args).pack(tx))
        assert len(msgs) == 1 and msgs[0].get_type() == name
        self.v._handle(msgs[0])
        return msgs[0]

    def reply(self, name, delay=LATENCY, **fields):
        self.later(delay, lambda: self.feed(name, **fields))

    def heartbeat(self, mode=0, armed=False, vtype=None, **kw):
        kw.setdefault("autopilot", M.MAV_AUTOPILOT_ARDUPILOTMEGA)
        self.feed("HEARTBEAT", type=(self.v.vehicle_type or 2) if vtype is None else vtype, custom_mode=mode,
                  base_mode=1 | (128 if armed else 0), mavlink_version=3, **kw)

    def ack(self, cmd, result=0, delay=LATENCY, target_system=GCS, **kw):
        self.reply("COMMAND_ACK", delay, command=cmd, result=result, target_system=target_system, target_component=SOURCE_COMPONENT, **kw)

    # ---- what the GCS sent
    def of(self, *names):
        return [m for m in self.sent if m.get_type() in names]

    def commands(self):
        return [m.command for m in self.of("COMMAND_LONG")]

    def times(self, name):
        return [t for m, t in zip(self.sent, self.sent_at) if m.get_type() == name]


def _lengths(cls):
    """Array length of each field in declaration order (0 = not an array)."""
    wire = dict(zip(cls.ordered_fieldnames, cls.array_lengths))
    return [wire[n] for n in cls.fieldnames]


class Autopilot:
    """A well behaved ArduPilot for commands: acknowledges, changes the mode, arms, and reports both in the heartbeat."""

    def __init__(self, rig, mode=0, armed=False, results=None, silent=()):
        self.rig, self.mode, self.armed = rig, mode, armed
        self.results = results or {}         # command -> MAV_RESULT
        self.silent = set(silent)
        rig.on_send = self
        rig.heartbeat(mode, armed)

    def __call__(self, m):
        if m.get_type() == "MISSION_SET_CURRENT":
            self.rig.reply("MISSION_CURRENT", seq=m.seq, total=9)
        if m.get_type() not in ("COMMAND_LONG", "COMMAND_INT") or m.command in self.silent:
            return
        result = self.results.get(m.command, 0)
        self.rig.ack(m.command, result)
        if result == 0:
            if m.command == M.MAV_CMD_DO_SET_MODE:
                self.mode = int(m.param2)
            if m.command == M.MAV_CMD_COMPONENT_ARM_DISARM:
                self.armed = bool(m.param1)
            self.rig.later(0.5, lambda: self.rig.heartbeat(self.mode, self.armed))


class MissionStore:
    """The mission protocol of ArduPilot: one list per mission type; `drop(message)` returning True loses a message on the way
    to the vehicle, `mute(name, fields)` returning True loses one on the way back."""

    def __init__(self, rig, request="MISSION_REQUEST", drop=None, mute=None, repeat_s=1.0):
        self.rig, self.request, self.repeat_s = rig, request, repeat_s
        self.drop = drop or (lambda m: False)
        self.mute = mute or (lambda name, fields: False)
        self.items: dict[int, list] = {0: [], 1: [], 2: []}
        self.up = None                       # (mission type, count, received)
        self.download_acks: list = []
        rig.on_send = self

    def say(self, name, **fields):
        if not self.mute(name, fields):
            self.rig.reply(name, target_system=GCS, target_component=SOURCE_COMPONENT, **fields)

    def ask(self):
        """Requests the next item, and again when it does not arrive."""
        up = self.up
        mt, _count, got = up
        n = len(got)
        self.say(self.request, seq=n, mission_type=mt)
        self.rig.later(self.repeat_s, lambda: self.ask() if self.up is up and len(got) == n else None)

    def __call__(self, m):
        t = m.get_type()
        if self.drop(m):
            return
        if t == "MISSION_COUNT":
            self.up = (m.mission_type, m.count, [])
            if m.count:
                self.ask()
            else:
                self.finish()
        elif t == "MISSION_ITEM_INT" and self.up:
            mt, count, got = self.up
            if m.seq != len(got) or m.mission_type != mt:
                return
            got.append(m)
            if len(got) == count:
                self.finish()
            else:
                self.ask()
        elif t == "MISSION_REQUEST_LIST":
            self.say("MISSION_COUNT", count=len(self.items[m.mission_type]), mission_type=m.mission_type)
        elif t == "MISSION_REQUEST_INT":
            i = self.items[m.mission_type][m.seq]
            self.say("MISSION_ITEM_INT", seq=m.seq, **{k: getattr(i, k) for k in (
                "frame", "command", "param1", "param2", "param3", "param4", "x", "y", "z", "mission_type")})
        elif t == "MISSION_CLEAR_ALL":
            self.items[m.mission_type] = []
            self.say("MISSION_ACK", type=0, mission_type=m.mission_type)
        elif t == "MISSION_ACK":
            self.download_acks.append((m.type, m.mission_type))

    def finish(self):
        mt, _count, got = self.up
        self.items[mt], self.up = got, None
        self.say("MISSION_ACK", type=0, mission_type=mt)


def item(seq, command=16, frame=3, lat=40.1, lon=30.2, alt=25.0, p=(0, 0, 0, 0), mt=0):
    """An item as it is stored on the vehicle."""
    return SimpleNamespace(seq=seq, command=command, frame=frame, param1=p[0], param2=p[1], param3=p[2], param4=p[3],
                           x=round(lat * 1e7), y=round(lon * 1e7), z=alt, mission_type=mt)
