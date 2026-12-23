"""link_security.yaml, area "link": who may talk to us over UDP and what happens under a flood."""
import threading
import time

import pytest

from app.link import SOURCE_COMPONENT
from app import link, safety
from app.settings import SETTINGS
from app.vehicle import Vehicle
from feature_utils import Clock, Encoder, Peer, drain, wait, mav


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def conn(clock):
    c = link.GuardedUdp("127.0.0.1", 0, clock=clock)
    yield c
    c.close()


@pytest.fixture
def peers(conn):
    made = []

    def make(sysid=1, **kw):
        made.append(Peer(conn.port_number, sysid, **kw))
        return made[-1]
    yield make
    for p in made:
        p.close()


def types(msgs):
    return [m.get_type() for m in msgs]


# ------------------------------------------------------------------ where we listen
def test_loopback_default():
    assert SETTINGS.get("local_only") is True
    c = link.open_link("udpin:0.0.0.0:0", 57600)
    try:
        assert c.port.getsockname()[0] == "127.0.0.1"
    finally:
        c.close()
    with pytest.raises(link.LinkRefused):                  # an explicit LAN address is refused, not silently changed
        link.open_link("udpin:192.0.2.10:14551", 57600)


def test_all_interfaces_warning(client):
    SETTINGS.force(local_only=False)
    c = link.open_link("udpin:0.0.0.0:0", 57600)
    try:
        assert c.port.getsockname()[0] == "0.0.0.0"
    finally:
        c.close()
    r = client.get("/api/settings").json()
    assert any(w["key"] == "local_only" for w in r["warnings"])
    SETTINGS.force(local_only=True)
    assert not client.get("/api/settings").json()["warnings"]


# ------------------------------------------------------------------ source lock
def test_first_autopilot_locks(conn, peers):
    a, b = peers(1), peers(2)
    a.tx(a.hb())
    assert [m.get_srcSystem() for m in drain(conn)] == [1]
    b.tx(b.hb())
    assert drain(conn) == []
    assert conn.stats()["locked"] == a.addr and conn.stats()["foreign_dropped"] == 1


def test_non_autopilot_no_lock(conn, peers):
    x, a = peers(9), peers(1)
    x.tx(x.other_hb(mav.MAV_TYPE_GCS), x.other_hb(mav.MAV_TYPE_ONBOARD_CONTROLLER), x.other_hb(mav.MAV_TYPE_ADSB))
    assert drain(conn) == [] and conn.stats()["locked"] is None
    a.tx(a.hb())
    assert types(drain(conn)) == ["HEARTBEAT"] and conn.stats()["locked"] == a.addr


def test_foreign_datagrams_filtered(conn, peers):
    a, b = peers(1), peers(2)
    a.tx(a.hb()); drain(conn)
    errors = conn.mav.total_receive_errors
    b.tx(b"\xfd\x99garbage" * 5, b.hb())
    assert drain(conn) == []
    assert conn.stats()["foreign_dropped"] == 2 and conn.mav.total_receive_errors == errors
    conn.mav.heartbeat_send(6, 8, 0, 0, 0)
    conn.mav.command_long_send(1, 1, 512, 0, 148, 0, 0, 0, 0, 0, 0)
    time.sleep(0.02)
    assert types(a.received()) == ["HEARTBEAT", "COMMAND_LONG"] and b.received() == []


def test_lock_exactly_five_seconds(conn, peers, clock):
    a, b = peers(1), peers(2)
    a.tx(a.hb()); drain(conn)
    clock.t += 5.0
    b.tx(b.hb())
    assert drain(conn) == [] and conn.stats()["locked"] == a.addr and conn.stats()["foreign_dropped"] == 1


def test_lock_reacquires_after_timeout(conn, peers, clock):
    a, a2 = peers(1), peers(1)                              # the same vehicle, new source port
    a.tx(a.hb()); drain(conn)
    clock.t += 5.01
    a2.tx(a2.other_hb(mav.MAV_TYPE_ONBOARD_CONTROLLER))
    assert drain(conn) == [] and conn.stats()["locked"] is None
    clock.t += 0.09
    a2.tx(a2.hb())
    assert types(drain(conn)) == ["HEARTBEAT"] and conn.stats()["locked"] == a2.addr
    a.received()
    conn.mav.heartbeat_send(6, 8, 0, 0, 0)
    time.sleep(0.02)
    assert len(a2.received()) == 1 and a.received() == []


def test_lock_silence_measured_from_owner(conn, peers, clock):
    a, b = peers(1), peers(1)                              # the same vehicle from another address
    a.tx(a.hb()); drain(conn)
    clock.t += 4; a.tx(a.att()); drain(conn)
    clock.t += 4; b.tx(b.hb())
    assert drain(conn) == [] and conn.stats()["locked"] == a.addr
    clock.t += 1.1; b.tx(b.hb())
    assert len(drain(conn)) == 1 and conn.stats()["locked"] == b.addr


def test_lock_off_accepts_everyone(conn, peers):
    SETTINGS.force(source_lock=False)
    a, b = peers(1), peers(2)
    a.tx(a.hb()); b.tx(b.hb())
    assert len(drain(conn)) == 2


def test_client_mode_ignores_other_senders(clock):
    """udpout: only the address we connected to may answer."""
    server = Peer(0)
    port = int(server.addr.split(":")[1])
    c = link.GuardedUdp("127.0.0.1", port, server=False, clock=clock)
    try:
        c.mav.heartbeat_send(6, 8, 0, 0, 0)
        gcs = ("127.0.0.1", c.port.getsockname()[1])
        other = Peer(gcs[1], 2); server.to = gcs
        other.tx(other.hb()); server.tx(server.hb())
        assert [m.get_srcSystem() for m in drain(c)] == [1]
        other.close()
    finally:
        c.close(); server.close()


def test_signed_vehicle_lock_needs_signed_heartbeat(conn, peers):
    """With a key active an attacker cannot hold the lock with unsigned heartbeats (denial of service)."""
    key = bytes(range(32))
    conn.setup_signing(key, sign_outgoing=True, allow_unsigned_callback=lambda *_: False)
    x, a = peers(1), peers(1, key=key)
    x.tx(x.hb()); drain(conn)
    assert conn.stats()["locked"] is None
    a.tx(a.hb())
    assert len(drain(conn)) == 1 and conn.stats()["locked"] == a.addr


# ------------------------------------------------------------------ flood guard (frame level, no socket losses)
def feed(conn, frames):
    return b"".join(conn.flood.filter(f, conn.clock()) for f in frames)


def test_flood_exact_budget(conn):
    e = Encoder()
    frames = [e.hb()] + [e.att()] * 1999
    assert len(feed(conn, frames)) == sum(map(len, frames))
    assert conn.stats()["flood_dropped"] == 0 and not conn.stats()["flooding"]
    assert feed(conn, [e.att()]) == b"" and conn.stats()["flood_dropped"] == 1


def test_flood_telemetry_first(conn, clock):
    e = Encoder()
    tele = [e.att(), e.vfr_hud(1, 1, 1, 1, 1, 1), e.global_position_int(1, 0, 0, 0, 0, 0, 0, 0, 0)]
    for _s in range(4):
        out = feed(conn, (tele * 1000)[:2999] + [e.hb()])
        assert out.endswith(e.hb()[:1]) or len(out)         # something still flows
        assert mav.MAVLink(None).parse_buffer(out)[-1].get_type() == "HEARTBEAT"
        clock.t += 1
    n = conn.stats()["flood_dropped"]
    assert n >= 3900 and conn.stats()["flooding"]
    for _s in range(5):
        feed(conn, tele * 3); clock.t += 1
    assert conn.stats()["flood_dropped"] == n and not conn.stats()["flooding"]


def test_flood_preserves_protected_messages(conn):
    e = Encoder()
    feed(conn, [e.att()] * 3500)
    keep = [e.hb(), e.statustext(4, b"warn"), e.command_ack(400, 0), e.param_value(b"X", 1.0, 9, 1, 0),
            e.mission_count(254, SOURCE_COMPONENT, 3), e.mission_item_int(254, SOURCE_COMPONENT, 0, 3, 16, 0, 1, 0, 0, 0, 0, 1, 2, 3),
            e.sys_status(0, 0, 0, 0, 12000, 100, 80, 0, 0, 0, 0, 0, 0)]
    assert feed(conn, keep) == b"".join(keep)
    # also when several frames share one datagram
    assert conn.flood.filter(e.att() + keep[1] + e.att(), conn.clock()) == keep[1]


def test_flood_guard_off(conn):
    SETTINGS.force(flood_guard=False)
    e = Encoder()
    frames = [e.att()] * 5000
    assert len(feed(conn, frames)) == sum(map(len, frames)) and conn.stats()["flood_dropped"] == 0


def test_foreign_flood_isolation(conn, peers):
    a, b = peers(1), peers(2)
    a.tx(a.hb()); drain(conn)
    got = 0
    pkt = b.att()
    for i in range(30):
        b.tx(*[pkt] * 100); a.tx(a.att(i))
        got += types(drain(conn, 0.003)).count("ATTITUDE")
    s = conn.stats()
    assert s["foreign_dropped"] > 2500 and s["flood_dropped"] == 0 and got == 30


# ------------------------------------------------------------------ GCS heartbeat (real threads and time)
@pytest.fixture
def live(monkeypatch):
    """A Vehicle connected over a real socket; the vehicle side sends a heartbeat every 0.5 s."""
    monkeypatch.setattr(Vehicle, "_request_version", lambda self: None)
    v = Vehicle()
    stop = threading.Event()
    probe = link.GuardedUdp("127.0.0.1", 0); port = probe.port_number; probe.close()
    p = Peer(port)

    def beat():
        while not stop.wait(0.2):
            p.tx(p.hb())
    threading.Thread(target=beat, daemon=True).start()
    safety.PRESENCE.seen()
    v.connect(f"udpin:127.0.0.1:{port}", timeout=5)
    yield v, p, Peer(port)
    stop.set(); v.disconnect(); p.close()


def flood_for(p, seconds, each=None):
    pkt, times = p.att(), []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        p.tx(*[pkt] * 40)
        if each:
            each()
        times += [time.monotonic() for m in p.received() if m.get_type() == "HEARTBEAT"]
        time.sleep(0.01)
    return times


def test_gcs_heartbeat_under_flood(live):
    v, p, _x = live
    times = flood_for(p, 5, safety.PRESENCE.seen)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) >= 4 and max(gaps) < 2.0, gaps


def test_gcs_heartbeat_stops_unwatched(live, monkeypatch):
    v, p, _x = live
    safety.PRESENCE.seen(); t0 = time.monotonic()
    times = flood_for(p, 6)
    assert times and times[-1] - t0 <= 3.5


def test_link_stats_in_flight_state(live):
    v, p, x = live
    x.tx(x.hb())
    assert wait(lambda: v.link_stats()["foreign_dropped"] == 1)
    assert v.link_stats()["locked"] == p.addr
