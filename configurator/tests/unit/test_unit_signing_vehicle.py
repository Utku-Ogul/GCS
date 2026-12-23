"""Key file, and turning signing on, off and over. Real MAVLink signatures, simulated autopilot, virtual time."""
import json

import pytest

from app.link import SOURCE_COMPONENT
from app import vehicle as vmod
from app.vehicle import VehicleError, load_labels, load_signing_keys, save_signing_keys, set_label, signing_timestamp
from pymavlink import mavutil
from app import platform_files
from platform_checks import assert_private
from test_unit_vehicle_rig import M, Out, bench, hb  # noqa: F401

K1, K2, K3 = bytes(range(32)), bytes(range(1, 33)), bytes([7] * 32)


# ------------------------------------------------------------------ key file
def write_raw(content):
    vmod.SIGNING_FILE.parent.mkdir(parents=True, exist_ok=True)
    vmod.SIGNING_FILE.write_bytes(content)


@pytest.mark.parametrize("content", [None, b"", b"{", b"[]", b"null", b"42", b'"text"', b"\xff\xfe\x00", b'{"1": "00"', b"{}"])
def test_missing_or_damaged_file(content):
    if content is not None:
        write_raw(content)
    assert load_signing_keys() == {} and load_labels() == {}
    save_signing_keys({"1": K1.hex()})
    assert load_signing_keys() == {"1": K1.hex()}


@pytest.mark.parametrize("labels", [None, [], "x", 5])
def test_damaged_labels(labels):
    write_raw(json.dumps({"1": K1.hex(), "_labels": labels}).encode())
    assert load_labels() == {} and load_signing_keys()["1"] == K1.hex()


def test_entries_that_are_not_text_are_no_keys():
    write_raw(json.dumps({"1": K1.hex(), "2": 5, "3": None, "4": ["a"], "_labels": {"1": "x"}}).encode())
    assert load_signing_keys() == {"1": K1.hex()}


def test_unreadable_file(monkeypatch):
    write_raw(b"{}")
    vmod.SIGNING_FILE.unlink()
    vmod.SIGNING_FILE.mkdir()                               # reading gives an OSError
    assert load_signing_keys() == {}


def test_labels_and_keys_do_not_disturb_each_other():
    save_signing_keys({"1": K1.hex(), "2": K2.hex()})
    set_label(1, "Survey")
    set_label(2, "\u00c7apa")
    save_signing_keys({"1": K3.hex()})
    assert load_signing_keys() == {"1": K3.hex()} and load_labels() == {"1": "Survey", "2": "\u00c7apa"}
    set_label(1, "New")
    assert load_labels()["1"] == "New" and load_signing_keys() == {"1": K3.hex()}


def no_disk(*_a):
    raise OSError("disk full")


def test_file_is_private_from_the_first_moment(monkeypatch):
    """Also the temporary file: it holds the same key."""
    checked = []
    real = platform_files.os.replace

    def replace(a, b):
        assert_private(a)
        checked.append(b)
        real(a, b)
    monkeypatch.setattr(platform_files.os, "replace", replace)
    save_signing_keys({"1": K1.hex()})
    assert checked == [vmod.SIGNING_FILE]
    assert_private(vmod.SIGNING_FILE)
    assert [p.name for p in vmod.SIGNING_FILE.parent.iterdir()] == ["signing_keys.json"]


def test_failed_write_keeps_the_old_keys(monkeypatch):
    save_signing_keys({"1": K1.hex()})
    monkeypatch.setattr(platform_files.os, "replace", no_disk)
    with pytest.raises(OSError):
        save_signing_keys({"1": K2.hex()})
    assert load_signing_keys() == {"1": K1.hex()}


# ------------------------------------------------------------------ the signing time never goes back
def test_time_continues_after_the_clock_went_back(bench):  # noqa: F811
    """MAVLink signing: the timestamp is stored and must not decrease, or the vehicle treats our packets as replayed."""
    bench.time.time = lambda: 1.8e9
    first = signing_timestamp()
    bench.time.time = lambda: 1.7e9
    assert signing_timestamp() == first
    bench.time.time = lambda: 1.8e9 + 1
    assert signing_timestamp() == first + 100_000


def test_time_starts_at_least_where_asked(bench):  # noqa: F811
    bench.time.time = lambda: 1.8e9
    first = signing_timestamp()
    assert signing_timestamp(first + 5) == first + 5 == signing_timestamp()
    assert signing_timestamp(first - 5) == first + 5


@pytest.mark.parametrize("stored_value", ["x", None, -5, 1.5, True, 2**48, [1]])
def test_damaged_stored_time_is_ignored(bench, stored_value):  # noqa: F811
    write_raw(json.dumps({"1": K1.hex(), "_timestamp": stored_value}).encode())
    bench.time.time = lambda: 1420070400 + 10
    assert signing_timestamp() == 1_000_000 and load_signing_keys() == {"1": K1.hex()}


def test_time_without_a_disk(monkeypatch):
    monkeypatch.setattr(platform_files, "write_private", no_disk)
    assert signing_timestamp() > 0


def test_time_and_keys_do_not_disturb_each_other():
    save_signing_keys({"1": K1.hex()})
    set_label(1, "Survey")
    t = signing_timestamp()
    save_signing_keys({"2": K2.hex()})
    assert load_signing_keys() == {"2": K2.hex()} and load_labels() == {"1": "Survey"}
    assert json.loads(vmod.SIGNING_FILE.read_text(encoding="utf-8"))["_timestamp"] == t


# ------------------------------------------------------------------ simulated autopilot that signs
class Air:
    """The autopilot side of SETUP_SIGNING. `key`: its key. accept=False: a radio link, ArduPilot ignores the message there."""

    def __init__(self, bench, key=None, accept=True):  # noqa: F811
        self.bench, self.key, self.accept, self.setups = bench, None, accept, []
        self.rx = M.MAVLink(None)
        self.rx.robust_parsing = True
        self.out = Out()
        self.tx = M.MAVLink(self.out, srcSystem=1, srcComponent=1)
        self.use(key)

    def use(self, key):
        self.key = key
        for s in (self.tx.signing, self.rx.signing):
            s.secret_key, s.sign_outgoing, s.timestamp = key, key is not None, signing_timestamp()
        self.rx.signing.allow_unsigned_callback = lambda *_a: False

    def write(self, packet):                                # everything the ground station sends
        for m in self.rx.parse_buffer(packet) or []:
            if m.get_type() == "SETUP_SIGNING":
                self.setups.append((m.target_system, m.target_component, bytes(m.secret_key), m.initial_timestamp, bool(packet[2] & 1)))
                if self.accept:
                    self.use(bytes(m.secret_key) if any(m.secret_key) else None)

    def packet(self, armed=False):
        self.out.packets.clear()
        self.tx.heartbeat_send(2, 3, 128 if armed else 0, 0, 3)
        return self.out.packets[0]


class SignConn:
    """A connection with pymavlink's own signing code."""
    setup_signing = mavutil.mavfile.setup_signing
    disable_signing = mavutil.mavfile.disable_signing

    def __init__(self, air):
        self.mav = M.MAVLink(air, srcSystem=254, srcComponent=SOURCE_COMPONENT)
        self.mav.robust_parsing = True


@pytest.fixture
def rig(bench):  # noqa: F811
    """rig(vehicle key, stored key, accept): vehicle object, autopilot; a heartbeat arrives every 0.5 s of virtual time."""
    def make(key=None, stored=None, accept=True):
        v, _ap = bench.vehicle()
        air = Air(bench, key, accept)
        v.conn = SignConn(air)

        def deliver():
            bench.advance(0.5)
            for m in v.conn.mav.parse_buffer(air.packet()) or []:
                if m.get_type() != "BAD_DATA":
                    v._handle(m)
        v.beat = deliver
        bench.before_wait = lambda: bench.inbox or bench.inbox.append(deliver)
        if stored:
            save_signing_keys({"1": stored.hex()})
            v._apply_signing()
        deliver()
        return v, air
    return make


def stored():
    return load_signing_keys().get("1")


def works(v):
    """Does a heartbeat of the vehicle still get through?"""
    v.last_heartbeat = 0
    v.beat()
    return v.last_heartbeat > 0


# ------------------------------------------------------------------ on
def test_first_key(rig):
    v, air = rig()
    t = signing_timestamp()
    v.enable_signing(K1)
    assert len(air.setups) == 1
    system, component, key, ts, was_signed = air.setups[0]
    assert (system, component, key, was_signed) == (1, 1, K1, False) and t <= ts <= signing_timestamp()
    assert stored() == K1.hex() and works(v)
    st = v.signing_status()
    assert st["active"] and st["key_stored"] and st["vehicle_signed"] and st["bad_signatures"] == 0
    assert v.conn.mav.signing.sign_outgoing is True


def test_first_signed_packet_is_newer_than_the_setup_message(rig, bench):  # noqa: F811
    """The vehicle starts its clock at the time in SETUP_SIGNING: our packets must not be older, or they count as replayed."""
    v, air = rig()
    sent = []

    def heartbeat():                                       # sent before the first answer of the vehicle can correct our clock
        if not sent:
            sent.append(v.conn.mav.signing.timestamp)
        v.beat()
    bench.before_wait = lambda: bench.inbox or bench.inbox.append(heartbeat)
    v.enable_signing(K1)
    assert sent[0] > air.setups[0][3]


def test_default_key_is_random(rig):
    keys = []
    for _i in range(2):
        v, air = rig()
        v.enable_signing()
        keys.append(air.setups[0][2])
        assert stored() == keys[-1].hex()
    assert keys[0] != keys[1] and all(any(k) for k in keys)


def test_change_of_key_is_signed_with_the_old_one(rig):
    """ArduPilot takes a new key over a radio only when the message is signed with the present key."""
    v, air = rig(K1, K1)
    assert v.signing_active and v.vehicle_signed
    v.enable_signing(K2)
    assert [(s[2], s[4]) for s in air.setups] == [(K2, True)] and stored() == K2.hex() and works(v)


@pytest.mark.parametrize("old", [None, K1])
def test_key_not_accepted_restores_everything(rig, bench, old):  # noqa: F811
    v, air = rig(old, old, accept=False)
    t = bench.now
    with pytest.raises(VehicleError, match="USB"):
        v.enable_signing(K2)
    assert stored() == (old.hex() if old else None) and v.signing_active is bool(old) and v.signing_key_stored is bool(old)
    assert v.conn.mav.signing.secret_key == old and works(v), "we must not lock ourselves out"
    assert 6 <= bench.now - t < 8


def test_keys_of_other_vehicles_stay(rig):
    v, _air = rig()
    save_signing_keys({"7": K3.hex()})
    v.enable_signing(K1)
    assert load_signing_keys() == {"1": K1.hex(), "7": K3.hex()}
    v.disable_signing()
    assert load_signing_keys() == {"7": K3.hex()}


def test_key_is_saved_before_the_vehicle_gets_it(rig, monkeypatch):
    v, air = rig()
    monkeypatch.setattr(platform_files, "write_private", no_disk)
    with pytest.raises(VehicleError, match="disk full"):
        v.enable_signing()
    assert air.setups == [] and works(v) and not v.signing_active


def test_key_is_not_lost_when_the_link_is_interrupted(rig, bench):  # noqa: F811
    v, air = rig()
    bench.before_wait = None                                # nothing arrives any more, but the vehicle did get the key
    with pytest.raises(VehicleError):
        v.enable_signing()
    assert air.key and air.key.hex() in vmod.SIGNING_FILE.read_text(encoding="utf-8")


@pytest.mark.parametrize("call", ["enable_signing", "disable_signing"])
@pytest.mark.parametrize("state,error", [("armed", "ARMED"), ("lost", "not connected"), ("closed", "not connected"), ("plain", "does not support")])
def test_refused(rig, bench, call, state, error):  # noqa: F811
    v, air = rig(K1, K1)
    if state == "armed":
        v.armed = True
    elif state == "lost":
        v.last_heartbeat = bench.now - 5
    elif state == "closed":
        v.conn = None
    else:
        v.conn = type("Plain", (), {"mav": v.conn.mav})()
    with pytest.raises(VehicleError, match=error):
        getattr(v, call)()
    assert air.setups == [] and stored() == K1.hex()


# ------------------------------------------------------------------ taking over a key set on another computer
def test_adopt_the_key_of_the_vehicle(rig):
    v, air = rig(K1)
    assert v.vehicle_signed and not v.signing_active
    v.enable_signing(K1)
    assert air.setups == [] and stored() == K1.hex() and v.signing_active and works(v)


def test_wrong_key_is_not_adopted(rig):
    """The vehicle signs with K1, the user types K2: nothing may be stored and the link must keep working."""
    v, air = rig(K1)
    with pytest.raises(VehicleError):
        v.enable_signing(K2)
    assert stored() is None and not v.signing_active and v.conn.mav.signing.secret_key is None and works(v)
    assert air.key == K1


def test_wrong_key_is_not_adopted_after_an_earlier_signed_session(rig):
    v, air = rig(K1, K1)
    v.disable_signing()
    air.use(K3)                                            # another ground station turns signing on with its own key
    v.beat()
    assert v.vehicle_signed and not v.signing_active
    with pytest.raises(VehicleError):
        v.enable_signing(K2)
    assert stored() is None and works(v)


# ------------------------------------------------------------------ a key the vehicle never confirmed
def test_unconfirmed_key_is_found_again_at_the_next_connection(rig, bench):  # noqa: F811
    v, air = rig(K1, K1)
    beat, bench.before_wait = bench.before_wait, None
    with pytest.raises(VehicleError):
        v.enable_signing(K2)                                # the vehicle took it, the link was interrupted
    assert stored() == K1.hex() and vmod.load_pending() == {"1": K2.hex()} and air.key == K2
    bench.before_wait = beat
    v.conn, v.signing_active = SignConn(air), False
    v.beat()
    assert v._adopt_pending() is True
    assert stored() == K2.hex() and vmod.load_pending() == {} and v.signing_active and works(v)


def test_unconfirmed_key_is_not_used_if_it_is_wrong(rig, bench):  # noqa: F811
    v, air = rig(K1, K1, accept=False)
    with pytest.raises(VehicleError):
        v.enable_signing(K2)
    v.conn, v.signing_active = SignConn(air), False
    v.beat()
    assert v._adopt_pending() is False and stored() == K1.hex() and works(v)
    v._apply_signing()
    assert v.signing_active and works(v)


@pytest.mark.parametrize("pending", [{}, [], {"1": "zz"}, {"2": K1.hex()}])
def test_no_usable_unconfirmed_key(rig, bench, pending):  # noqa: F811
    v, air = rig(K1)
    write_raw(json.dumps({"_pending": pending}).encode())
    t = bench.now
    assert v._adopt_pending() is False and bench.now == t and stored() is None


@pytest.mark.parametrize("pending", [False, True])
def test_adopted_key_that_cannot_be_saved(rig, monkeypatch, pending):
    """The link must go on as before, without a key that would be gone at the next start."""
    v, _air = rig(K1)
    if pending:
        write_raw(json.dumps({"_pending": {"1": K1.hex()}}).encode())
    monkeypatch.setattr(platform_files, "write_private", no_disk)
    if pending:
        assert v._adopt_pending() is False
    else:
        with pytest.raises(VehicleError, match="disk full"):
            v.enable_signing(K1)
    assert not v.signing_active and v.conn.mav.signing.secret_key is None and works(v)


def test_confirmed_key_is_no_longer_pending(rig):
    v, _air = rig()
    v.enable_signing(K1)
    assert vmod.load_pending() == {}


# ------------------------------------------------------------------ off
def test_off(rig):
    v, air = rig(K1, K1)
    v.disable_signing()
    assert [(s[2], s[3], s[4]) for s in air.setups] == [(bytes(32), 0, True)], "all-zero key, and this message itself is signed"
    assert stored() is None and works(v)
    st = v.signing_status()
    assert not (st["active"] or st["key_stored"] or st["vehicle_signed"])
    assert v.conn.mav.signing.secret_key is None and v.conn.mav.signing.sign_outgoing is False


def test_off_not_accepted_keeps_key_and_protection(rig, bench):  # noqa: F811
    v, air = rig(K1, K1, accept=False)
    with pytest.raises(VehicleError, match="key is kept"):
        v.disable_signing()
    assert stored() == K1.hex() and v.signing_active and works(v)
    air.use(None)
    assert not works(v), "unsigned packets are refused again"


# ------------------------------------------------------------------ stored key, status
def test_apply_signing_opens_the_lock_for_the_real_vehicle(bench):  # noqa: F811
    """The locked sender does not sign although the vehicle has a key: the lock is released, but only then."""
    for signs, released in ((False, 1), (True, 0)):
        v, _ap = bench.vehicle()
        calls = []
        v.conn = type("C", (SignConn,), {"release_lock": lambda self, calls=calls: calls.append(1)})(Air(bench))
        save_signing_keys({"1": K1.hex()})
        v.vehicle_signed = signs
        v._apply_signing()
        assert len(calls) == released and v.signing_active


def test_next_connection_continues_where_this_one_stopped(rig):
    v, _air = rig(K1, K1)
    ahead = v.conn.mav.signing.timestamp = signing_timestamp() + 50_000_000
    v.disconnect()
    assert v.conn is None and signing_timestamp() == ahead


def test_apply_signing_uses_the_present_time(rig):
    v, _air = rig(K1, K1)
    assert abs(v.conn.mav.signing.timestamp - signing_timestamp()) < 6_000_000


def test_only_radio_status_may_be_unsigned(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    allowed = [i for i in range(70000) if v._allow_unsigned(M.MAVLink(None), i)]
    assert allowed == [109]                                 # MAVLink common.xml: RADIO_STATUS


@pytest.mark.parametrize("sender_key,offset,passes", [(K1, 0, True), (K2, 0, False), (None, 0, False), (K1, -5_900_000, True), (K1, -7_000_000, False)])
def test_signature_and_age(rig, sender_key, offset, passes):
    """A new stream may be at most one minute (6 000 000 units of 10 us) behind."""
    v, air = rig(K1)
    v.conn.setup_signing(K1, allow_unsigned_callback=v._allow_unsigned, initial_timestamp=signing_timestamp())
    v.conn.mav.signing.stream_timestamps.clear()
    air.use(sender_key)
    air.tx.signing.timestamp += offset
    assert works(v) is passes


def test_replayed_packet_does_not_arm_or_disarm(rig):
    v, air = rig(K1, K1)
    old = air.packet(armed=False)
    new = air.packet(armed=True)
    for p in (old, new, old):
        for m in v.conn.mav.parse_buffer(p) or []:
            if m.get_type() != "BAD_DATA":
                v._handle(m)
    assert v.armed is True and v.conn.mav.signing.badsig_count == 1


def test_status_counters(rig):
    v, air = rig(K1, K1)
    air.use(None)
    v.beat(), v.beat()
    air.use(K2)
    air.tx.signing.timestamp += 100
    v.beat()
    st = v.signing_status()
    assert (st["rejected"], st["bad_signatures"]) == (3, 1)
    v.signing_active = False
    assert (v.signing_status()["rejected"], v.signing_status()["bad_signatures"]) == (0, 0)


def test_status_without_connection():
    st = vmod.Vehicle().signing_status()
    assert st == {"key_stored": False, "label": "", "active": False, "vehicle_signed": False, "rejected": 0, "bad_signatures": 0, "mismatch": None}


# ------------------------------------------------------------------ the stored key does not fit (any more)
@pytest.mark.parametrize("now_uses,mismatch", [(None, "unsigned"), (K2, "key"), (K1, None)])
def test_vehicle_that_stops_using_the_key_in_the_middle_is_noticed(rig, bench, now_uses, mismatch):  # noqa: F811
    v, air = rig(K1, K1)
    assert v.connected and v.signing_status()["mismatch"] is None
    air.use(now_uses)
    for _i in range(20):
        v.beat()
    assert v.connected is (mismatch is None) and v.signing_status()["mismatch"] == mismatch
    bench.advance(4)                                       # nothing arrives at all: that is a lost link, not a wrong key
    assert v.signing_status()["mismatch"] is None


def test_right_key_passes_the_check_at_once(rig, bench):  # noqa: F811
    v, _air = rig(K1, K1)
    t = bench.now
    v._check_key(v._attempt)
    assert bench.now == t and v.conn is not None


@pytest.mark.parametrize("vehicle_key,error", [(None, "does not sign"), (K2, "does not fit")])
def test_wrong_stored_key_ends_the_connection_with_the_reason(rig, bench, vehicle_key, error):  # noqa: F811
    v, _air = rig(vehicle_key, K1)
    v.conn.close = lambda: None
    t = bench.now
    with pytest.raises(VehicleError, match=error):
        v._check_key(v._attempt)
    assert bench.now - t < 5 and v.conn is None and stored() == K1.hex()


def test_key_in_use_is_not_forgotten(rig):
    v, _air = rig(K1, K1)
    with pytest.raises(VehicleError, match="turn signing off"):
        v.forget_key(1)
    assert stored() == K1.hex() and works(v)


def test_forgotten_key_brings_a_lost_link_back(rig):
    v, air = rig(K1, K1)
    set_label(1, "Survey")
    air.use(None)
    for _i in range(12):
        v.beat()
    assert not v.connected
    v.forget_key(1)
    assert works(v) and not v.signing_active and stored() is None and load_labels() == {}


def test_forgetting_without_a_disk_changes_nothing(rig, monkeypatch):
    v, _air = rig(K1, K1)
    v.last_heartbeat = 0
    monkeypatch.setattr(platform_files, "write_private", no_disk)
    with pytest.raises(VehicleError, match="disk full"):
        v.forget_key(1)
    assert v.signing_active and stored() == K1.hex()
