"""The control lease: exactly one browser commands the vehicle, and in flight control never changes hands silently."""
import random
import threading

import pytest

from app.operators import LEASE_S, Operators, clean_name, client_id, public_id
from app.safety import SafetyError
from app.settings import SETTINGS

A, B, C = ("browser-a-0123456789", "browser-b-0123456789", "browser-c-0123456789")


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ops():
    o = Operators()
    o.clock = Clock()
    o.reset()
    return o


def refused(code, fn, *a, **kw):
    with pytest.raises(SafetyError) as e:
        fn(*a, **kw)
    assert e.value.code == code
    return e.value


# ------------------------------------------------------------------ identity
@pytest.mark.parametrize("value,ok", [("a" * 16, True), ("a" * 64, True), ("A-z_0123456789-_", True), ("a" * 15, False), ("a" * 65, False), ("", False),
                                      (None, False), ("a" * 15 + " ", False), ("a" * 15 + "é", False), ("a" * 15 + "/", False), ("a" * 20 + "\n\n", False),
                                      ("<script>alert(1)</script>", False), ("a" * 20 + ";x", False)])
def test_client_id(value, ok):
    assert client_id(value) == (value if ok else None)


@pytest.mark.parametrize("value,expected", [
    ("Utku", "Utku"), (None, "X"), ("", "X"), ("   ", "X"), ("%20%20", "X"), ("  a b ", "a b"), ("%C3%87a%C4%9Fr%C4%B1", "\u00c7a\u011fr\u0131"), ("a%0Ab%00c%1b[0m", "abc[0m"),
    ("n" * 40, "n" * 40), ("n" * 41, "n" * 40), ("n" * 5000, "n" * 40), ("%E2%80%AEevil", "evil"), ("%", "%"), ("50%", "50%"), ("\t\r\n", "X")])
def test_clean_name(value, expected):
    assert clean_name(value, "X") == expected


def test_public_id_does_not_reveal_the_secret_one():
    ids = {public_id(c) for c in (A, B, C)}
    assert len(ids) == 3 and all(len(i) == 10 and i not in A + B + C for i in ids)
    assert public_id(A) == public_id(A)


# ------------------------------------------------------------------ decision table
def prepare(o, state):
    if state != "nobody yet":
        assert o.permit(A, False)
    if state == "expired":
        o.clock.t += LEASE_S
    if state == "released":
        o.release(A)


# state, armed, who -> allowed, holder afterwards when acquiring
TABLE = [
    ("nobody yet", False, A, True, A), ("nobody yet", False, None, True, None), ("nobody yet", True, A, True, A), ("nobody yet", True, None, True, None),
    ("live", False, A, True, A), ("live", False, B, False, A), ("live", False, None, False, A),
    ("live", True, A, True, A), ("live", True, B, False, A), ("live", True, None, False, A),
    ("expired", False, A, True, A), ("expired", False, B, True, B), ("expired", False, None, True, A),
    ("expired", True, A, True, A), ("expired", True, B, False, A), ("expired", True, None, False, A),
    ("released", False, A, False, None), ("released", False, B, True, B), ("released", False, None, True, None),
    ("released", True, A, False, None), ("released", True, B, False, None), ("released", True, None, True, None),
]


@pytest.mark.parametrize("state,armed,who,allowed,holder", TABLE)
def test_permit(ops, state, armed, who, allowed, holder):
    prepare(ops, state)
    assert ops.permit(who, armed) is allowed
    assert ops.holder == holder


@pytest.mark.parametrize("state,armed,who,allowed,holder", TABLE)
def test_permit_without_acquiring_never_moves_control(ops, state, armed, who, allowed, holder):
    prepare(ops, state)
    before = ops.holder
    assert ops.permit(who, armed, acquire=False) is allowed
    assert ops.holder == before


@pytest.mark.parametrize("who", [A, B, None])
@pytest.mark.parametrize("armed", [False, True])
def test_protection_switched_off(ops, who, armed):
    ops.permit(A, False)
    SETTINGS.force(operator_lock=False)
    assert ops.permit(who, armed) is True and ops.holder == A
    assert ops.status(who, armed) == {"lock": False, "you": "operator", "holder": None, "free": True, "need_confirm": False, "waiting": []}


# ------------------------------------------------------------------ time
def test_lease_ends_exactly_after_its_time(ops):
    ops.permit(A, False)
    ops.clock.t += LEASE_S - 0.001
    assert not ops.permit(B, False)
    ops.clock.t = 1000.0 + LEASE_S
    assert ops.permit(B, False) and ops.holder == B


def test_every_look_renews_the_lease(ops):
    ops.permit(A, True)
    for _i in range(20):
        assert ops.permit(A, True, acquire=False)
        ops.clock.t += LEASE_S - 1
        assert not ops.permit(B, True) and not ops.permit(B, False)


def test_refused_requests_do_not_renew_the_lease(ops):
    ops.permit(A, False)
    for _i in range(10):
        ops.clock.t += 1
        assert _i == 9 or not ops.permit(B, False)
    assert ops.permit(B, False)


def test_operator_returns_after_a_long_pause_in_flight(ops):
    ops.permit(A, True)
    ops.clock.t += 3600
    assert not ops.permit(B, True)
    assert ops.permit(A, True)
    assert not ops.permit(B, True)


# ------------------------------------------------------------------ taking over
@pytest.mark.parametrize("state,armed,confirm,code", [
    ("nobody yet", False, False, None), ("nobody yet", True, False, None), ("live", False, False, 423), ("live", False, True, 423), ("live", True, False, 423),
    ("live", True, True, 423), ("expired", False, False, None), ("expired", False, True, None), ("expired", True, False, 409), ("expired", True, True, None),
    ("released", False, False, None), ("released", True, False, None)])
def test_take(ops, state, armed, confirm, code):
    prepare(ops, state)
    before = ops.holder
    if code:
        assert refused(code, ops.take, B, armed, confirm).need_confirm is (code == 409)
        assert ops.holder == before
    else:
        ops.take(B, armed, confirm)
        assert ops.holder == B and ops.permit(B, armed)
        assert not ops.permit(A, armed)


def test_take_without_identity(ops):
    for confirm in (False, True):
        refused(422, ops.take, None, False, confirm)
    assert ops.holder is None


def test_take_by_the_holder_renews(ops):
    ops.permit(A, False)
    ops.clock.t += 9
    ops.take(A, True)
    ops.clock.t += 9
    refused(423, ops.take, B, False)


def test_who_gave_up_control_must_ask_for_it_again(ops):
    ops.permit(A, False)
    ops.release(A)
    ops.clock.t += 1000
    assert not ops.permit(A, False)             # its open screen must not grab control back
    ops.take(A, False)
    assert ops.holder == A
    ops.clock.t += LEASE_S
    ops.permit(B, False)
    ops.clock.t += LEASE_S
    assert ops.permit(A, False) and ops.holder == A          # the old "gave up" mark is gone


# ------------------------------------------------------------------ release and hand over
@pytest.mark.parametrize("who", [B, None, ""])
def test_only_the_holder_releases_or_gives(ops, who):
    ops.permit(A, False)
    ops.status(B, False)
    refused(423, ops.release, who)
    refused(423, ops.give, who, public_id(B))
    assert ops.holder == A and ops.permit(A, False)


def test_release_in_flight_needs_a_confirmation(ops):
    """The heartbeat ends with the control: the GCS failsafe of the vehicle acts."""
    ops.permit(A, True)
    with pytest.raises(SafetyError) as e:
        ops.release(A, True)
    assert e.value.need_confirm and "ARMED" in str(e.value) and ops.holder == A
    refused(423, ops.release, B, True, True)
    ops.release(A, True, True)
    assert ops.holder is None


def test_nobody_in_control_nothing_to_release(ops):
    for who in (A, None):
        refused(423, ops.release, who)


@pytest.mark.parametrize("armed", [False, True])
def test_give(ops, armed):
    ops.permit(A, armed)
    ops.status(B, armed), ops.status(C, armed)
    ops.give(A, public_id(C))
    assert ops.holder == C
    assert not ops.permit(A, armed) and not ops.permit(B, armed) and ops.permit(C, armed)
    ops.clock.t += LEASE_S
    if not armed:
        assert not ops.permit(A, armed)          # A gave control away and does not get it back by itself


def test_new_holder_gets_a_full_lease(ops):
    ops.permit(A, False)
    ops.clock.t += 9
    ops.status(B, False)
    ops.give(A, public_id(B))
    ops.clock.t += 9
    refused(423, ops.take, C, False)


@pytest.mark.parametrize("to", [public_id(A), public_id(C), "", B, "0" * 10])
def test_give_to_somebody_who_is_not_waiting(ops, to):
    ops.permit(A, False)
    ops.status(A, False), ops.status(B, False)
    refused(404, ops.give, A, to)
    assert ops.holder == A and ops.permit(A, False)


def test_give_to_somebody_who_left(ops):
    ops.permit(A, False)
    ops.status(B, False)
    ops.clock.t += LEASE_S
    ops.permit(A, False)
    refused(404, ops.give, A, public_id(B))
    assert ops.holder == A


# ------------------------------------------------------------------ status
def test_status_for_everybody(ops):
    ops.permit(A, False)
    a, b = ops.status(A, False, "Ada"), ops.status(B, False, "Bob")
    assert a["you"] == "operator" and a["holder"] == "Ada" and a["free"] is False and a["lock"] is True
    assert b["you"] == "waiting" and b["holder"] == "Ada" and b["waiting"] == []          # only the holder sees who waits
    assert ops.status(A, False, "Ada")["waiting"] == [{"id": public_id(B), "name": "Bob"}]
    assert A not in str(b) and B not in str(ops.status(A, False))
    assert ops.status(None, False)["you"] == "waiting"


def test_status_without_a_name(ops):
    ops.permit(A, False)
    assert public_id(A)[:4] in ops.status(A, False)["holder"]


@pytest.mark.parametrize("state,armed,free,confirm", [
    ("nobody yet", False, True, False), ("nobody yet", True, True, False), ("live", True, False, False), ("live", False, False, False),
    ("expired", False, True, False), ("expired", True, True, True), ("released", True, True, False)])
def test_status_announces_what_take_will_ask(ops, state, armed, free, confirm):
    prepare(ops, state)
    s = ops.status(B, armed)
    assert (s["free"], s["need_confirm"]) == (free, confirm)


def test_looking_at_the_status_does_not_renew_or_take(ops):
    assert ops.status(B, False)["you"] == "waiting" and ops.holder is None
    ops.permit(A, False)
    for _i in range(5):
        ops.clock.t += 2
        ops.status(A, False)
    assert ops.status(B, False)["free"] is True


def test_waiting_list_is_bounded_and_recovers(ops):
    ops.permit(A, False)
    ops.status(A, False)
    for i in range(500):
        ops.status(f"flood-{i:020d}", False)
    assert len(ops.status(A, False)["waiting"]) <= 50
    ops.clock.t += LEASE_S
    ops.permit(A, False)
    ops.status(A, False)
    ops.status(B, False, "Bob")
    assert [w["name"] for w in ops.status(A, False)["waiting"]] == ["Bob"]


def test_reset_forgets_everything(ops):
    ops.permit(A, False)
    ops.status(B, False)
    ops.release(A)
    ops.reset()
    assert ops.permit(A, True) and ops.holder == A and ops.status(A, True)["waiting"] == []


# ------------------------------------------------------------------ many at the same time
def rush(n, fn):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait(5)
        try:
            out[i] = fn(i)
        except SafetyError as e:
            out[i] = e.code
    ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    return out


@pytest.mark.parametrize("how", ["permit", "take"])
def test_only_one_wins_the_race(ops, how):
    ids = [f"racer-{i:020d}" for i in range(12)]
    for _round in range(25):
        ops.reset()
        out = rush(12, lambda i: ops.permit(ids[i], False) if how == "permit" else ops.take(ids[i], False) or True)
        assert out.count(True) == 1 and ids[out.index(True)] == ops.holder


def test_only_one_forced_takeover_wins(ops):
    ids = [f"racer-{i:020d}" for i in range(12)]
    for _round in range(25):
        ops.reset()
        ops.permit(A, True)
        ops.clock.t += LEASE_S
        out = rush(12, lambda i: ops.take(ids[i], True, True) or True)
        assert out.count(True) == 1 and out.count(423) == 11
        assert not ops.permit(A, True)


@pytest.mark.parametrize("seed", range(20))
def test_random_sequences_keep_the_rules(ops, seed):
    """Whatever happens: one holder, a live holder is never displaced, and in flight only take/give/release move control."""
    rnd, last_ok, ids = random.Random(seed), {}, (A, B, C)
    armed = False
    for _step in range(400):
        ops.clock.t += rnd.choice((0, 0.5, 3, 11))
        who, act, before = rnd.choice(ids), rnd.choice(("permit", "permit", "look", "take", "release", "give", "arm")), ops.holder
        live = before is not None and ops.clock.t - last_ok.get(before, -1e9) < LEASE_S
        ever = before is not None or bool(last_ok)
        try:
            if act == "arm":
                armed = not armed
            elif act == "look":
                ops.status(who, armed)
            elif act == "give":
                to = rnd.choice(ids)
                ops.give(who, public_id(to))
                last_ok[to] = ops.clock.t
                assert who == before != to
            elif act == "release":
                ops.release(who)
                assert who == before and ops.holder is None
            elif act == "take":
                confirm = rnd.random() < 0.5
                ops.take(who, armed, confirm)
                assert who == before or (not live and (confirm or not armed or before is None))
                last_ok[who] = ops.clock.t
            elif ops.permit(who, armed):
                assert ops.holder == who
                assert who == before or (not live and not (armed and ever))
                last_ok[who] = ops.clock.t
            else:
                assert who != before
        except SafetyError:
            assert ops.holder == before
