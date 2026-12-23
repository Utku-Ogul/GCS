"""Test bench for the vehicle tests: virtual time and a simulated autopilot, without threads, sockets or sleeping.

The vehicle object is always a private one; the global VEHICLE is never touched. `Bench.wait` replaces Condition.wait: it
delivers the next message the simulated autopilot has sent, or lets the virtual clock run to the end of the wait.
"""
from __future__ import annotations

import time as real_time
from types import SimpleNamespace

import pytest

from app import vehicle as vmod      # before pymavlink: it selects MAVLink 2
from pymavlink import mavutil

M = mavutil.mavlink
ARMED = M.MAV_MODE_FLAG_SAFETY_ARMED
F32, I8, I16, I32 = (M.MAV_PARAM_TYPE_REAL32, M.MAV_PARAM_TYPE_INT8, M.MAV_PARAM_TYPE_INT16, M.MAV_PARAM_TYPE_INT32)
INT_RANGE = {I8: (-128, 127), I16: (-32768, 32767), I32: (-2**31, 2**31 - 1)}


class Out:
    def __init__(self):
        self.packets: list[bytes] = []

    def write(self, b):
        self.packets.append(bytes(b))


def wire(msg, sysid=1, comp=1, seq=0):
    """The message as it arrives: packed and parsed by the real MAVLink code (float32 rounding, truncated strings...)."""
    tx = M.MAVLink(Out(), srcSystem=sysid, srcComponent=comp)
    tx.seq = seq
    rx = M.MAVLink(None)
    return rx.parse_buffer(msg.pack(tx))[0]


def hb(armed=False, sysid=1, comp=1, mav_type=M.MAV_TYPE_QUADROTOR, autopilot=M.MAV_AUTOPILOT_ARDUPILOTMEGA, base=0):
    return wire(M.MAVLink_heartbeat_message(mav_type, autopilot, base | (ARMED if armed else 0), 5, 4, 3), sysid, comp)


def pv(name, value, ptype=F32, count=10, index=0, sysid=1, comp=1):
    return wire(M.MAVLink_param_value_message(name.encode(), value, ptype, count, index), sysid, comp)


def text(t, sysid=1, comp=1, sev=6):
    return wire(M.MAVLink_statustext_message(sev, t.encode() if isinstance(t, str) else t), sysid, comp)


def fw(major, minor, patch, kind=255, sysid=1, comp=1):
    v = major << 24 | minor << 16 | patch << 8 | kind
    return wire(M.MAVLink_autopilot_version_message(0, v, 0, 0, 0, [0] * 8, [0] * 8, [0] * 8, 0, 0, 0), sysid, comp)


class Autopilot:
    """Answers the parameter protocol like ArduPilot. Every message to it is recorded in `sent` as (name, arguments)."""

    def __init__(self, bench, params, sysid=1, comp=1):
        self.bench, self.sysid, self.comp = bench, sysid, comp
        self.table: dict[str, list] = {n: (list(v) if isinstance(v, tuple) else [float(v), F32]) for n, v in params.items()}
        self.sent: list[tuple[str, tuple]] = []
        self.on_list = self.on_read = self.on_set = None       # replace the default reaction
        self.reveal: dict[str, dict] = {}                      # writing this parameter makes others visible
        self.limits: dict[str, tuple] = {}                     # the vehicle clamps to this range

    def pv(self, name, index=None, count=None, value=None):
        names = list(self.table)
        v, t = self.table[name]
        return pv(name, v if value is None else value, t, len(names) if count is None else count,
                  names.index(name) if index is None else index, self.sysid, self.comp)

    def queue(self, *msgs):
        self.bench.inbox.extend(msgs)

    def names(self, kind):
        return [a for n, a in self.sent if n == kind]

    def writes(self):
        return [(a[2].decode(), a[3]) for a in self.names("param_set_send")]

    # ---- messages from the ground station
    def param_request_list_send(self, *a):
        self.sent.append(("param_request_list_send", a))
        (self.on_list or (lambda: self.queue(*[self.pv(n) for n in self.table])))()

    def param_request_read_send(self, *a):
        self.sent.append(("param_request_read_send", a))
        if a[3] < 0:                                           # asked for by name; ArduPilot does not answer for an unknown one
            if a[2].decode() in self.table:
                self.queue(self.pv(a[2].decode()))
            return
        (self.on_read or (lambda i: self.queue(self.pv(list(self.table)[i]))))(a[3])

    def param_set_send(self, *a):
        self.sent.append(("param_set_send", a))
        (self.on_set or self.store)(a[2].decode(), a[3])

    def store(self, name, value):
        if name not in self.table:
            return                                             # ArduPilot does not answer for an unknown name
        t = self.table[name][1]
        if t in INT_RANGE:
            lo, hi = INT_RANGE[t]
            value = float(max(lo, min(hi, int(value + (0.01 if value >= 0 else -0.01)))))
        if name in self.limits:
            value = max(self.limits[name][0], min(self.limits[name][1], value))
        self.table[name][0] = value
        for n, v in self.reveal.pop(name, {}).items():
            self.table[n] = [float(v), F32]
        self.queue(self.pv(name, index=65535))

    def __getattr__(self, name):
        if not name.endswith("_send"):
            raise AttributeError(name)
        return lambda *a, **kw: self.sent.append((name, a))


class Conn:
    def __init__(self, mav):
        self.mav, self.closed = mav, 0

    def close(self):
        self.closed += 1


class Bench:
    """Virtual time + condition variable + message queue."""

    def __init__(self, monkeypatch):
        self.now, self.inbox, self.depth = 1000.0, [], 0
        self.before_wait = None
        self.time = SimpleNamespace(monotonic=lambda: self.now, time=real_time.time, strftime=real_time.strftime, sleep=self.advance)
        self.started = []                                  # background work is recorded, never run
        monkeypatch.setattr(vmod, "time", self.time)
        monkeypatch.setattr(vmod, "start_thread", lambda f, *a: self.started.append((f, a)))

    def advance(self, dt):
        self.now += dt

    def __enter__(self):
        self.depth += 1
        return self

    def __exit__(self, *exc):
        self.depth -= 1

    def notify_all(self):
        assert self.depth, "notify without holding the lock"

    def wait(self, left):
        assert self.depth and left > 0
        if self.before_wait:
            self.before_wait()
        if self.inbox:
            m = self.inbox.pop(0)
            self.now += 0.001
            m() if callable(m) else self.v._handle(m)
        else:
            self.now += left

    def vehicle(self, params=None, armed=False, loaded=True, sysid=1):
        v = self.v = vmod.Vehicle()
        v._cv = self
        ap = Autopilot(self, params or {}, sysid)
        v.conn, v.url = Conn(ap), "test:"
        v._handle(hb(armed, sysid=sysid))
        v.fw_version = "4.7.0"
        v.last_heartbeat = 1e9                                 # stays connected; tests of staleness set their own value
        if loaded:
            for n in ap.table:
                v._handle(ap.pv(n))
        return v, ap


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setattr(vmod, "BACKUP_DIR", tmp_path / "backups")
    return Bench(monkeypatch)


# ------------------------------------------------------------------ the bench itself must be trustworthy
def test_rig_speaks_mavlink2():
    assert M.WIRE_PROTOCOL_VERSION == "2.0" and hb().get_msgbuf()[0] == 0xFD


def test_rig_time_is_virtual(bench):
    v, _ap = bench.vehicle()
    t0 = real_time.monotonic()
    assert v._wait(lambda: False, 3600) is False
    assert bench.now == pytest.approx(4600) and real_time.monotonic() - t0 < 1


def test_rig_autopilot_answers_like_ardupilot(bench):
    _v, ap = bench.vehicle({"A": (3, I8), "B": 0.5})
    ap.param_set_send(1, 1, b"A", 300.0, I8)
    ap.param_set_send(1, 1, b"NOPE", 1.0, I8)
    assert [(m.param_id, m.param_value, m.param_index, m.param_count) for m in bench.inbox] == [("A", 127.0, 65535, 2)]
