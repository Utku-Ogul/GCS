"""Parameter download and verified single write against a simulated autopilot (virtual time)."""
import math
import random
import struct
import threading

import pytest

from app import vehicle as vmod
from app.vehicle import VehicleError
from test_unit_vehicle_rig import F32, I8, I16, I32, M, bench, hb, pv, text  # noqa: F401

NAMES = [f"P{i:03d}" for i in range(10)]
TEN = {n: float(i) for i, n in enumerate(NAMES)}


def f32(x):
    return struct.unpack("f", struct.pack("f", x))[0]


def reads(ap):
    return [a[3] for a in ap.names("param_request_read_send")]


# ------------------------------------------------------------------ download
def test_download_complete_list(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    assert v.fetch_params() == 10
    assert v.params == TEN and v.param_count == 10 and v.param_indexes == set(range(10))
    assert ap.sent == [("param_request_list_send", (1, 1))]
    assert v.params_loading is False


def test_download_talks_to_the_locked_vehicle(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False, sysid=9)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[1:]])
    v.fetch_params()
    assert [(n, a) for n, a in ap.sent] == [("param_request_list_send", (9, 1)), ("param_request_read_send", (9, 1, b"", 0))]


def test_download_is_allowed_while_armed(bench):  # noqa: F811
    """Reconnecting to a flying vehicle must still give the parameters."""
    v, _ap = bench.vehicle(TEN, armed=True, loaded=False)
    assert v.fetch_params() == 10


def test_download_forgets_the_old_list(bench):  # noqa: F811
    v, _ap = bench.vehicle(TEN)
    v.params["GONE"], v.param_types["GONE"], v.param_indexes = 1.0, F32, {77, 99}
    v.fetch_params()
    assert v.params == TEN and "GONE" not in v.param_types and v.param_indexes == set(range(10))


@pytest.mark.parametrize("lost", [[0], [9], [4], [0, 9], [3, 4, 5], list(range(9)), list(range(1, 10))])
def test_missing_entries_are_requested_by_index(bench, lost):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for i, n in enumerate(NAMES) if i not in lost])
    assert v.fetch_params() == 10
    assert reads(ap) == lost and len(ap.names("param_request_list_send")) == 1
    assert v.params == TEN


@pytest.mark.parametrize("seed", range(8))
def test_out_of_order_and_duplicates(bench, seed):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    rnd = random.Random(seed)
    order = NAMES * 3
    rnd.shuffle(order)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in order])
    assert v.fetch_params() == 10
    assert v.params == TEN and reads(ap) == []


def test_duplicates_do_not_hide_a_missing_entry(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[:9] * 2])
    v.fetch_params()
    assert reads(ap) == [9] and v.params == TEN


def test_answer_with_index_65535_does_not_count_as_a_list_entry(bench):  # noqa: F811
    """An operator (or another GCS) writes a parameter during the download: its answer carries no index."""
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[:9]], ap.pv(NAMES[9], index=65535))
    v.fetch_params()
    assert reads(ap) == [9] and v.param_indexes == set(range(10))


def test_loss_repeated_in_every_round(bench):  # noqa: F811
    """Each request of a missing entry is answered for the first index only: progress round by round."""
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[:8]])
    asked = []

    def on_read(i):
        asked.append(i)
        if asked.count(i) == i - 7:                # index 8 answers the first, index 9 the second request
            ap.queue(ap.pv(NAMES[i]))
    ap.on_read = on_read
    assert v.fetch_params() == 10
    assert asked == [8, 9, 9]


def test_silent_vehicle(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: None
    t = bench.now
    with pytest.raises(VehicleError, match="0/0"):
        v.fetch_params()
    assert len(ap.names("param_request_list_send")) >= 3 and reads(ap) == []
    assert bench.now - t <= 60 and v.params_loading is False


def test_first_list_request_lost(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    asked = []

    def on_list():
        asked.append(1)
        if len(asked) == 2:
            ap.queue(*[ap.pv(n) for n in NAMES])
    ap.on_list = on_list
    assert v.fetch_params() == 10 and len(asked) == 2


def test_permanently_missing_entry_is_an_error(bench):  # noqa: F811
    """An incomplete list must never pass for a complete one: the arming and writing rules rely on it."""
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES if n != "P004"])
    ap.on_read = lambda i: None
    with pytest.raises(VehicleError, match="9/10"):
        v.fetch_params()
    assert set(reads(ap)) == {4} and v.params_loading is False
    assert len(v.params) < v.param_count


def test_link_lost_half_way(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[:5]])
    ap.on_read = lambda i: None
    with pytest.raises(VehicleError, match="5/10"):
        v.fetch_params()


@pytest.mark.parametrize("missing", [200, 201, 450])
def test_at_most_200_requests_per_round(bench, missing):  # noqa: F811
    params = {f"L{i:04d}": i for i in range(500)}
    v, ap = bench.vehicle(params, loaded=False)
    names = list(params)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in names[missing:]])
    burst, bursts = [0], []

    def before():
        if burst[0]:
            bursts.append(burst[0])
        burst[0] = 0

    def on_read(i):
        burst[0] += 1
        ap.queue(ap.pv(names[i]))
    ap.on_read, bench.before_wait = on_read, before
    assert v.fetch_params() == 500
    assert max(bursts) == 200 and sum(bursts) == missing


def test_time_limit_is_respected(bench):  # noqa: F811
    """A vehicle that never stops sending the same entry must not hold the request for ever."""
    v, ap = bench.vehicle(TEN, loaded=False)

    def again():
        bench.advance(1)
        v._handle(ap.pv("P000"))
        ap.queue(again)
    ap.on_list, ap.on_read = (lambda: ap.queue(again)), lambda i: None
    t = bench.now
    with pytest.raises(VehicleError, match="incomplete"):
        v.fetch_params(timeout=20)
    assert bench.now - t < 22


def test_slow_radio_is_not_interrupted(bench):  # noqa: F811
    """1.4 s between two entries is still a running stream (the limit is 1.5 s of silence)."""
    v, ap = bench.vehicle(TEN, loaded=False)

    def entry(n):
        def deliver():
            bench.advance(1.4)
            v._handle(ap.pv(n))
        return deliver
    ap.on_list = lambda: ap.queue(*[entry(n) for n in NAMES])
    assert v.fetch_params() == 10 and reads(ap) == []


def test_count_grows_during_the_download(bench):  # noqa: F811
    """Another GCS enables a group: the vehicle now has 12 entries, the last two were never streamed."""
    v, ap = bench.vehicle(TEN, loaded=False)

    def on_list():
        ap.queue(*[ap.pv(n, count=10) for n in NAMES[:9]])
        ap.table.update(NEW1=[1.0, F32], NEW2=[2.0, F32])
        ap.queue(ap.pv(NAMES[9], count=12))
    ap.on_list = on_list
    assert v.fetch_params() == 12
    assert reads(ap) == [10, 11] and v.params["NEW2"] == 2.0


def test_count_shrinks_during_the_download(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(ap.pv("P000"), ap.pv("P001"), ap.pv("P009"), ap.pv("P003", index=3, count=4))      # index 2 is lost
    ap.on_read = lambda i: None
    with pytest.raises(VehicleError):
        v.fetch_params()


def test_loading_flag_is_visible_during_the_download_and_cleared_after_an_error(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    seen = []
    ap.on_list = lambda: seen.append((v.params_loading, v.status()["params_loading"])) or 1 / 0
    with pytest.raises(ZeroDivisionError):
        v.fetch_params()
    assert seen == [(True, True)] and v.params_loading is False
    assert v._op_lock.acquire(blocking=False), "the lock must be free again"


def test_download_without_vehicle(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN)
    v.last_heartbeat = bench.now - 6
    with pytest.raises(VehicleError, match="not connected"):
        v.fetch_params()
    assert ap.sent == [] and v.params == TEN, "the known values stay when the request is refused"


def test_two_downloads_do_not_overlap(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    started, entered = threading.Event(), []
    v._op_lock.acquire()

    def second():
        started.set()
        v.fetch_params()
        entered.append(1)
    t = threading.Thread(target=second, daemon=True)
    t.start()
    assert started.wait(5)
    t.join(0.05)
    assert t.is_alive() and ap.sent == []
    v._op_lock.release()
    t.join(5)
    assert entered == [1] and v.params == TEN


# ------------------------------------------------------------------ single write
@pytest.mark.parametrize("ptype,old,value", [
    (F32, 0.0, 0.135), (F32, 1.0, 0.1), (F32, 1.0, 1e-3), (F32, 0.0, -45.5), (F32, 0.0, 3.0e38), (F32, 5.0, 0.0), (F32, 0.0, 16777216.0),
    (I8, 0.0, 1.0), (I8, 0.0, 127.0), (I8, 0.0, -128.0), (I16, 0.0, 32767.0), (I16, 0.0, -1.0), (I32, 0.0, 65535.0), (I32, 1.0, 0.0),
    (I32, 0.0, 16777215.0)])
def test_write_is_verified(bench, ptype, old, value):  # noqa: F811
    v, ap = bench.vehicle({"X": (old, ptype)})
    got = v.set_param("X", value)
    assert got == f32(value) and v.params["X"] == got
    assert ap.sent == [("param_set_send", (1, 1, b"X", value, ptype))], "exactly one write, with the type the vehicle reported"


def test_write_uses_float_for_an_unknown_type(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    v.param_types.clear()
    v.set_param("X", 2)
    assert ap.names("param_set_send")[0][4] == F32


@pytest.mark.parametrize("ptype,value,stored", [(I8, 2.5, 2), (I8, 300.0, 127), (I8, -200.0, -128), (I16, 40000.0, 32767), (I32, 0.4, 0)])
def test_integer_parameter_that_cannot_hold_the_value(bench, ptype, value, stored):  # noqa: F811
    v, ap = bench.vehicle({"X": (1, ptype)})
    with pytest.raises(VehicleError, match=f"returned {stored}"):
        v.set_param("X", value)
    assert v.params["X"] == stored and len(ap.writes()) == 1


@pytest.mark.parametrize("answer", [0.0, -7.0, 6.99, 7.01, 70.0, math.nan, math.inf])
def test_different_answer_is_an_error_and_not_repeated(bench, answer):  # noqa: F811
    """The vehicle refuses (keeps the old value) or limits it: the operator must see it."""
    v, ap = bench.vehicle({"X": 1})
    ap.on_set = lambda n, val: ap.queue(ap.pv(n, index=65535, value=answer))
    with pytest.raises(VehicleError, match="^X: wrote 7, the vehicle returned"):
        v.set_param("X", 7)
    assert len(ap.writes()) == 1 and str(v.params["X"]) == str(f32(answer))


@pytest.mark.parametrize("value", [math.nan])
def test_nan_is_never_confirmed(bench, value):  # noqa: F811
    v, _ap = bench.vehicle({"X": 1})
    with pytest.raises(VehicleError):
        v.set_param("X", value)


def test_value_outside_float32_is_not_sent_as_something_else(bench):  # noqa: F811
    """1e39 does not fit: the real encoder refuses it, no packet leaves."""
    out = []
    mav = M.MAVLink(type("F", (), {"write": lambda self, b: out.append(b)})(), 254, 190)
    v, _ap = bench.vehicle({"X": 1})
    v.conn.mav = mav
    with pytest.raises((OverflowError, struct.error, VehicleError)):
        v.set_param("X", 1e39)
    assert out == [] and v.params["X"] == 1.0


@pytest.mark.parametrize("retries,timeout", [(3, 1.5), (1, 1.5), (5, 0.5)])
def test_no_answer(bench, retries, timeout):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    ap.on_set, t = (lambda n, val: None), bench.now
    with pytest.raises(VehicleError, match="X: no confirmation"):
        v.set_param("X", 2, retries=retries, timeout=timeout)
    assert ap.writes() == [("X", 2.0)] * retries
    assert bench.now - t == pytest.approx(retries * timeout) and v.params["X"] == 1.0


@pytest.mark.parametrize("answered", [1, 2, 3])
def test_lost_packets_are_repeated(bench, answered):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    ap.on_set = lambda n, val: ap.store(n, val) if len(ap.writes()) == answered else None
    assert v.set_param("X", 2) == 2.0
    assert len(ap.writes()) == answered


def test_answer_for_another_parameter_is_not_a_confirmation(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": 1, "Y": 2, "XX": 3})
    ap.on_set = lambda n, val: ap.queue(ap.pv("Y", value=7), ap.pv("XX", value=7), text("X 7"), hb())
    with pytest.raises(VehicleError, match="no confirmation"):
        v.set_param("X", 7)


def test_answer_of_another_vehicle_is_not_a_confirmation(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    ap.on_set = lambda n, val: ap.queue(pv("X", val, sysid=2))
    with pytest.raises(VehicleError, match="no confirmation"):
        v.set_param("X", 7)
    assert v.params["X"] == 1.0


def test_writing_the_same_value_still_needs_an_answer(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    assert v.set_param("X", 1) == 1.0
    ap.on_set = lambda n, val: None
    with pytest.raises(VehicleError):
        v.set_param("X", 1)


@pytest.mark.parametrize("ptype,value", [(I32, 16777217), (I32, -16777217), (I32, 2**31 - 1), (5, 4294967295), (F32, 1e39), (F32, -1e39),
                                         (F32, math.inf), (F32, math.nan)])
def test_value_that_would_arrive_changed_is_not_sent(bench, ptype, value):  # noqa: F811
    v, ap = bench.vehicle({"X": (1, ptype)})
    with pytest.raises(VehicleError, match="^X: .*nothing was sent"):
        v.set_param("X", value)
    assert ap.sent == [] and v.params["X"] == 1.0


@pytest.mark.parametrize("value", [16777216, 16777218, -16777216, 2**30, 2**31 - 128])
def test_large_exact_integers_are_written(bench, value):  # noqa: F811
    v, ap = bench.vehicle({"X": (1, I32)})
    ap.on_set = lambda n, val: ap.queue(ap.pv(n, index=65535, value=val))
    assert v.set_param("X", value) == value


def test_download_does_not_go_on_with_another_vehicle(bench):  # noqa: F811
    v, ap = bench.vehicle(TEN, loaded=False)
    ap.on_list = lambda: ap.queue(*[ap.pv(n) for n in NAMES[:5]], lambda: setattr(v, "conn", object()))
    with pytest.raises(VehicleError, match="closed or changed"):
        v.fetch_params()
    assert reads(ap) == [] and v.params_loading is False


def test_write_does_not_go_on_with_another_vehicle(bench):  # noqa: F811
    """Neither a repetition nor the answer of the new vehicle counts."""
    v, ap = bench.vehicle({"X": 1})
    ap.on_set = lambda n, val: ap.queue(lambda: (setattr(v, "conn", object()), v._handle(ap.pv("X", value=2))))
    with pytest.raises(VehicleError, match="closed or changed"):
        v.set_param("X", 2)
    assert len(ap.writes()) == 1


def test_unknown_name_gets_no_confirmation(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": 1})
    with pytest.raises(VehicleError, match="NOPE: no confirmation"):
        v.set_param("NOPE", 1)
    assert "NOPE" not in v.params
