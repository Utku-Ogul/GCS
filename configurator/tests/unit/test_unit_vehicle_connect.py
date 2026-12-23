"""Connecting, the two threads, disconnecting. The link is an object in memory; real threads, no sockets, waits of milliseconds."""
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from app.link import SOURCE_COMPONENT
from app import link, safety, vehicle as vmod
from app.settings import SETTINGS
from app.vehicle import VehicleError
from test_unit_vehicle_rig import M, Out, fw, hb, pv, text

KEY = bytes(range(32))


class FakeLink:
    """Like a pymavlink connection: a real MAVLink encoder; `feed` puts messages into the receive queue."""

    def __init__(self, *msgs, version=(4, 7, 1)):
        self.out, self.q, self.closed, self.signing, self.fits = Out(), queue.Queue(), 0, None, True      # fits: the stored key is right
        self.mav = M.MAVLink(self.out, srcSystem=link.SOURCE_SYSTEM, srcComponent=link.SOURCE_COMPONENT)
        self.version = version
        self.feed(*msgs)

    def feed(self, *msgs):
        for m in msgs:
            self.q.put(m)

    def recv_match(self, blocking, timeout):
        asked = [m for m in self.sent() if m.get_type() == "COMMAND_LONG"] if self.version else []
        if asked:
            version, self.version = self.version, None
            return fw(*version, sysid=asked[0].target_system)
        try:
            m = self.q.get(timeout=0.005)
        except queue.Empty:
            return None
        if isinstance(m, Exception):
            raise m
        return m

    def setup_signing(self, key, **kw):
        self.signing = (key, kw)
        self.mav.signing.goodsig_count += self.fits

    def close(self):
        self.closed += 1

    def sent(self):
        return [M.MAVLink(None).parse_buffer(p)[0] for p in list(self.out.packets)]


def eventually(pred, timeout=3.0):
    gate, end = threading.Event(), time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        gate.wait(0.002)
    return bool(pred())


@pytest.fixture
def rig(monkeypatch):
    """rig(*links): a Vehicle whose next connections use these links; `opened` records the calls of open_link."""
    made = []

    def make(*links):
        v = vmod.Vehicle()
        v.opened, todo = [], list(links)

        def open_link(url, baud):
            v.opened.append((url, baud))
            c = todo.pop(0)
            if isinstance(c, Exception):
                raise c
            return c
        monkeypatch.setattr(link, "open_link", open_link)
        made.append(v)
        return v
    SETTINGS.force(record_telemetry=False)
    monkeypatch.setattr(safety, "PRESENCE", SimpleNamespace(active=lambda: False))
    yield make
    for v in made:
        v.disconnect()


def threads():
    return [t for t in threading.enumerate() if t.name in ("mavlink-reader", "mavlink-heartbeat")]


# ------------------------------------------------------------------ connect
def test_connect(rig):
    c = FakeLink(hb(sysid=3))
    v = rig(c)
    v.connect("/dev/ttyACM0", 57600, timeout=3)
    assert v.opened == [("/dev/ttyACM0", 57600)] and v.url == "/dev/ttyACM0" and v.conn is c
    assert v.connected and v.target_system == 3 and v.fw_version == "4.7.1"
    assert not v.signing_active and c.signing is None
    cmd = [m for m in c.sent() if m.get_type() == "COMMAND_LONG"]
    assert [(m.target_system, m.command, m.param1) for m in cmd] == [(3, 512, 148)]


def test_default_baud_rate(rig):
    v = rig(FakeLink(hb()))
    v.connect("COM3", timeout=3)
    assert v.opened == [("COM3", 115200)]


def test_our_identity_on_the_link(rig):
    """FS_GCS reacts to the heartbeat of MAV_GCS_SYSID only: the system ID of our packets matters."""
    c = FakeLink(hb())
    rig(c).connect("x", timeout=3)
    assert {(m.get_srcSystem(), m.get_srcComponent()) for m in c.sent()} == {(254, SOURCE_COMPONENT)}


@pytest.mark.parametrize("noise", [
    [], [hb(mav_type=M.MAV_TYPE_GCS, autopilot=M.MAV_AUTOPILOT_INVALID, sysid=255)],
    [hb(mav_type=M.MAV_TYPE_ADSB, autopilot=M.MAV_AUTOPILOT_INVALID)], [text("ArduCopter V4.6.0"), pv("A", 1)]])
def test_no_autopilot(rig, noise):
    c = FakeLink(*noise)
    v = rig(c)
    with pytest.raises(VehicleError, match="no autopilot heartbeat within 0 s"):
        v.connect("/dev/ttyACM0", timeout=0.05)
    assert v.conn is None and c.closed == 1 and not v.connected
    assert not [m for m in c.sent() if m.get_type() != "HEARTBEAT"], "no command to an unknown vehicle"
    assert eventually(lambda: not threads())


@pytest.mark.parametrize("url,local,hint", [("udpin:0.0.0.0:14550", True, True), ("udp:127.0.0.1:14550", True, True),
                                            ("udpin:0.0.0.0:14550", False, False), ("udpout:10.0.0.1:14550", True, False),
                                            ("tcp:127.0.0.1:5760", True, False), ("/dev/ttyUSB0", True, False)])
def test_hint_about_the_local_only_setting(rig, url, local, hint):
    SETTINGS.force(local_only=local)
    assert vmod.Vehicle.local_only_hint(url) is hint
    v = rig(FakeLink())
    with pytest.raises(VehicleError) as e:
        v.connect(url, timeout=0.02)
    assert ("Only this computer" in str(e.value)) is hint


def test_refused_address(rig):
    v = rig(link.LinkRefused("not allowed"))
    with pytest.raises(VehicleError, match="not allowed"):
        v.connect("udpin:192.0.2.1:14550")
    assert v.conn is None and not threads()


def test_serial_port_missing(rig):
    v = rig(OSError("no such port"))
    with pytest.raises(OSError, match="no such port"):
        v.connect("/dev/ttyACM9")
    assert v.conn is None and not v.connected and not threads()


def test_silent_about_its_version(rig, monkeypatch):
    """The connection is good even when the vehicle does not answer the version request."""
    v = rig(FakeLink(hb(), version=None))
    real = v._wait
    monkeypatch.setattr(v, "_wait", lambda p, t: real(p, 0.05 if t == 3 else t))
    v.connect("x", timeout=2)
    assert v.connected and v.fw_version is None and v.status()["metadata_version"] is None


# ------------------------------------------------------------------ reconnect, disconnect
def test_reconnect_forgets_the_first_vehicle(rig):
    a, b = FakeLink(hb(True, sysid=1), pv("A", 1)), FakeLink(hb(sysid=2, mav_type=M.MAV_TYPE_FIXED_WING), version=(4, 5, 0))
    v = rig(a, b)
    v.connect("one", timeout=3)
    assert eventually(lambda: v.params) and v.armed
    v.connect("two", timeout=3)
    assert a.closed == 1 and v.conn is b and v.url == "two"
    assert (v.target_system, v.armed, v.params, v.fw_version, v.kind) == (2, False, {}, "4.5.0", "plane")
    a.feed(hb(True, sysid=2))
    b.feed(text("alive", sysid=2))
    assert eventually(lambda: v.statustext == ["alive"]) and v.armed is False, "the old link must not be read any more"
    assert eventually(lambda: len(threads()) == 2), "one reader and one heartbeat thread"


def test_failed_reconnect_does_not_keep_the_first_vehicle(rig):
    v = rig(FakeLink(hb()), OSError("busy"))
    v.connect("one", timeout=3)
    with pytest.raises(OSError):
        v.connect("two")
    assert v.conn is None and v.target_system == 0 and not v.connected


# ------------------------------------------------------------------ several requests at once
def _in_thread(fn):
    out = []

    def run():
        try:
            out.append(fn())
        except Exception as e:      # noqa: BLE001
            out.append(e)
    t = threading.Thread(target=run)
    t.start()
    return t, out


def test_a_newer_connection_ends_the_waiting_one(rig):
    dead, good = FakeLink(), FakeLink(hb(sysid=7))
    v = rig(dead, good)
    t, out = _in_thread(lambda: v.connect("dead", timeout=30))
    assert eventually(lambda: v.conn is dead)
    assert v.connect("good", timeout=3) is good
    t.join(3)
    assert isinstance(out[0], VehicleError), "it must not say that it is connected"
    assert v.conn is good and v.url == "good" and v.target_system == 7 and dead.closed == 1 and good.closed == 0
    assert eventually(lambda: len(threads()) == 2)


def test_disconnect_ends_a_waiting_connection(rig):
    dead = FakeLink()
    v = rig(dead)
    t, out = _in_thread(lambda: v.connect("dead", timeout=30))
    assert eventually(lambda: v.conn is dead)
    v.disconnect()
    t.join(3)
    assert not t.is_alive() and isinstance(out[0], VehicleError) and v.conn is None and dead.closed == 1


def test_request_that_is_no_longer_wanted_changes_nothing(rig):
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    with pytest.raises(VehicleError):
        v.connect("late", wanted=lambda: False)
    assert v.conn is c and c.closed == 0 and v.opened == [("x", 115200)]


def test_nothing_of_the_old_vehicle_after_the_change(rig):
    """The old link still delivers messages until it is closed: forget() has to come after that."""
    a, b = FakeLink(hb()), FakeLink(hb(sysid=2))
    v = rig(a, b)
    v.connect("a", timeout=3)
    closed_then = []
    v.connect("b", timeout=3, forget=lambda: closed_then.append((a.closed, len(v.opened))))
    assert closed_then == [(1, 1)]


def test_a_slow_reader_does_not_read_the_next_link(rig):
    a, b = FakeLink(hb()), FakeLink(hb(sysid=2))
    v = rig(a, b)
    v.connect("a", timeout=3)
    old, gate, entered = v._reader, threading.Event(), threading.Event()
    real = a.recv_match

    def stuck(**kw):
        entered.set(); gate.wait(5)
        return real(**kw)
    a.recv_match = stuck
    assert entered.wait(3)
    v._reader = None                          # as after the 2 s that disconnect() waits
    v.connect("b", timeout=3)
    a.feed(text("from the old vehicle"))
    gate.set(); old.join(3)
    assert not old.is_alive() and "from the old vehicle" not in v.statustext and v.conn is b


def test_disconnect_stops_everything(rig):
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    v.disconnect()
    assert c.closed == 1 and v.conn is None and not v.connected and v._reader is None
    assert eventually(lambda: not threads())
    n = len(c.out.packets)
    v.disconnect()
    assert c.closed == 1 and len(c.out.packets) == n


def test_disconnect_survives_a_broken_port(rig):
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    c.close = lambda: 1 / 0
    v.disconnect()
    assert v.conn is None


def test_disconnect_from_the_reader_thread(rig):
    """A hook that disconnects runs in the reader thread itself: it must not wait for itself."""
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    reader = v._reader
    v.hooks.append(lambda m: v.disconnect() if m.get_type() == "STATUSTEXT" else None)
    c.feed(text("bye"))
    reader.join(1.5)
    assert not reader.is_alive() and v.conn is None


def test_disconnect_without_connection(rig):
    v = rig()
    v.disconnect()
    assert v.conn is None and v.status()["link_open"] is False and v.link_stats() is None


# ------------------------------------------------------------------ reader thread
def test_reader_survives_errors_and_garbage(rig):
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    c.feed(OSError("unplugged"), M.MAVLink_bad_data(b"\x01\x02", "Bad prefix"), M.MAVLink_unknown(60000, bytearray(b"\xfd" + bytes(20))),
           text("still here"))
    assert eventually(lambda: v.statustext == ["still here"]) and v._reader.is_alive()


def test_reader_records_what_it_accepts(rig):
    c = FakeLink(hb())
    v = rig(c)
    got = []
    v.recorder = SimpleNamespace(start=lambda: got.append("start"), stop=lambda: got.append("stop"), put=got.append)
    v.connect("x", timeout=3)
    packet = text("abc")
    c.feed(M.MAVLink_bad_data(b"\x01\x02", "Bad prefix"), packet)
    assert eventually(lambda: v.statustext == ["abc"])
    v.disconnect()
    assert got[:2] == ["stop", "start"] and got[-1] == "stop"
    assert bytes(packet.get_msgbuf()) in got and b"\x01\x02" not in got and all(isinstance(x, (bytes, str)) for x in got)


# ------------------------------------------------------------------ signing at connect
@pytest.mark.parametrize("stored,active", [({"1": KEY.hex()}, True), ({"2": KEY.hex()}, False), ({}, False), ({"1": ""}, False)])
def test_stored_key_is_used_for_its_own_vehicle(rig, stored, active):
    vmod.save_signing_keys(stored)
    vmod.set_label(1, "Survey")
    c = FakeLink(hb(sysid=1))
    v = rig(c)
    v.connect("x", timeout=3)
    st = v.signing_status()
    assert (st["active"], st["key_stored"], st["label"]) == (active, active, "Survey")
    assert (c.signing[0] == KEY and c.signing[1]["sign_outgoing"] is True) if active else c.signing is None


@pytest.mark.parametrize("unsigned", [True, False])
def test_stored_key_that_does_not_fit_is_named_and_can_be_removed(rig, monkeypatch, unsigned):
    """Every autopilot has ID 1 at first: a second drone meets the key of the first one. Connecting must not just run into a timeout."""
    vmod.save_signing_keys({"1": KEY.hex(), "7": KEY.hex()})
    vmod.set_label(1, "Survey")
    a, b = FakeLink(hb()), FakeLink(hb())
    a.fits = False
    v = rig(a, b)
    check = v._check_key

    def soon(mine):
        if unsigned:
            v._allow_unsigned(a.mav, M.MAVLINK_MSG_ID_HEARTBEAT)
        check(mine, 0.05)
    monkeypatch.setattr(v, "_check_key", soon)
    with pytest.raises(VehicleError, match="does not sign.*Settings > Security" if unsigned else "ID 1 does not fit.*Settings > Security"):
        v.connect("x", timeout=3)
    assert v.conn is None and a.closed and vmod.load_signing_keys()["1"], "nothing is removed without being asked"
    assert v.stored_keys() == [{"system": 1, "label": "Survey"}, {"system": 7, "label": ""}]
    v.forget_key(1)
    assert v.stored_keys() == [{"system": 7, "label": ""}]
    v.connect("x", timeout=3)
    assert v.connected and not v.signing_active and b.signing is None


@pytest.mark.parametrize("key", ["zz" * 32, "abc", "00 11 x"])
def test_damaged_key_gives_a_clear_error(rig, key):
    vmod.save_signing_keys({"1": key})
    v = rig(FakeLink(hb()))
    v.connect("x", timeout=3)                               # telemetry must work: the vehicle may be flying
    assert v.connected and not v.signing_active and not v.signing_status()["key_stored"]
    assert any("damaged" in m for m in v.statustext) and vmod.load_signing_keys() == {"1": key}


def test_short_key_is_not_used(rig):
    vmod.save_signing_keys({"1": "00ff"})
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    assert c.signing is None and not v.signing_active


# ------------------------------------------------------------------ sending from several threads
def test_packets_are_sent_one_at_a_time(rig):
    """The heartbeat thread and requests share the sequence number and the signing time: two sends must never overlap."""
    c = FakeLink(hb())
    inside, overlaps, both = [0], [], threading.Event()
    real = c.mav.send

    def send(msg, *a, **kw):
        inside[0] += 1
        if inside[0] > 1:
            overlaps.append(1)
            both.set()
        both.wait(0.01)                                   # give a second sender every chance to come in
        real(msg, *a, **kw)
        inside[0] -= 1
    c.mav.send = send
    v = rig(c)
    v.connect("x", timeout=3)
    ts = [threading.Thread(target=lambda: [c.mav.param_set_send(1, 1, b"A", 1.0, 9) for _i in range(5)]) for _t in range(4)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    seqs = [m.get_seq() for m in c.sent()]
    assert overlaps == [] and len(seqs) >= 20 and seqs == list(range(len(seqs)))


def test_sequence_number_wraps_after_255(rig):
    c = FakeLink(hb())
    v = rig(c)
    v.connect("x", timeout=3)
    c.mav.seq = 254
    c.out.packets.clear()
    for _i in range(3):
        v.conn.mav.param_request_list_send(1, 1)
    assert [m.get_seq() for m in c.sent()] == [254, 255, 0]


# ------------------------------------------------------------------ heartbeat of the ground station
class Stop:
    """Replaces the stop event: records the pauses and ends the loop after `rounds`."""

    def __init__(self, rounds, each=None):
        self.rounds, self.pauses, self.each = rounds, [], each

    def wait(self, pause):
        self.pauses.append(pause)
        if self.each:
            self.each(len(self.pauses))
        return len(self.pauses) >= self.rounds


@pytest.fixture
def beat(monkeypatch):
    """beat(present=[...]) runs the loop, one round per entry; returns the link and the pauses."""
    def run(present, always=False, broken=False, swap=None):
        v, c = vmod.Vehicle(), FakeLink()
        v.conn, v.always_heartbeat = c, always
        if broken:
            c.mav.send = lambda *a, **kw: (_ for _ in ()).throw(OSError("gone"))
        answers = iter(present)
        monkeypatch.setattr(safety, "PRESENCE", SimpleNamespace(active=lambda: next(answers)))
        v._stop = Stop(len(present), lambda n: setattr(v, "conn", FakeLink()) if n == swap else None)
        v._heartbeat_loop(c)
        return c, v._stop.pauses
    return run


def test_heartbeat_content_and_rate(beat):
    c, pauses = beat([True] * 3)
    assert pauses == [1.0] * 3 and len(c.sent()) == 3
    m = c.sent()[0]
    assert (m.type, m.autopilot, m.base_mode, m.custom_mode, m.system_status) == (M.MAV_TYPE_GCS, M.MAV_AUTOPILOT_INVALID, 0, 0, 0)
    assert (m.get_srcSystem(), m.get_srcComponent()) == (254, SOURCE_COMPONENT)


def test_no_heartbeat_without_an_operator(beat):
    """If nobody watches, the GCS failsafe of the vehicle must be able to act."""
    c, pauses = beat([False] * 5)
    assert c.out.packets == [] and pauses == [0.1] * 5, "checks often, so that the heartbeat returns quickly"


def test_heartbeat_follows_the_operator(beat):
    c, pauses = beat([True, False, False, True, False])
    assert len(c.sent()) == 2 and pauses == [1.0, 0.1, 0.1, 1.0, 0.1]


def test_always_heartbeat_for_scripts(beat):
    c, _p = beat([False] * 3, always=True)
    assert len(c.sent()) == 3
    assert vmod.Vehicle().always_heartbeat is False, "never on by default"


def test_heartbeat_thread_survives_a_broken_link(beat):
    c, pauses = beat([True] * 4, broken=True)
    assert len(pauses) == 4 and c.out.packets == []


def test_heartbeat_thread_ends_when_the_link_changes(beat):
    c, pauses = beat([True] * 5, swap=2)
    assert len(pauses) == 2 and len(c.sent()) == 2


def test_global_vehicle_does_not_beat_without_operator():
    assert vmod.VEHICLE.always_heartbeat is False
