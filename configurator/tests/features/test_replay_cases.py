"""operators_replay.yaml, area "replay": recording received packets and playing them back."""
import errno
import os
import struct
import time

import pytest

from app.link import SOURCE_COMPONENT
from app import link, telemetry
from app.flight import FLIGHT
from app.settings import SETTINGS
from app.telemetry import RECORDER, REPLAY
from app.vehicle import VEHICLE, Vehicle
from fakes import fake_vehicle
from platform_checks import assert_private, symlink
from feature_utils import A, Clock, Encoder, Peer, hdr, wait

T0 = 1_700_000_000_000_000


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(telemetry, "TLOG_DIR", tmp_path / "telemetry")
    (tmp_path / "telemetry").mkdir()
    yield tmp_path / "telemetry"
    REPLAY.stop()


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(REPLAY, "clock", c)
    monkeypatch.setattr(REPLAY, "threaded", False)            # the test calls tick() itself
    return c


def rec(t_s, packet):
    return struct.pack(">Q", T0 + int(t_s * 1e6)) + packet


def seconds(n, marker=lambda i: i):
    """One heartbeat and one VFR_HUD (altitude = marker) per second."""
    e = Encoder()
    return b"".join(rec(i, e.hb()) + rec(i, e.vfr_hud(0, 0, 0, 0, marker(i), 0)) + rec(i, e.global_position_int(
        1, 400000000 + i, 300000000, 0, i * 1000, 0, 0, 0, 0)) for i in range(n))


NAME = "20260101-120000_1.tlog"


def put(folder, data, name=NAME):
    (folder / name).write_bytes(data)
    return name


def do(client, action, value=None):
    return client.post("/api/replay/control", json={"action": action, **({} if value is None else {"value": value})}, headers=hdr(A))


def open_(client, name=NAME):
    return client.post("/api/replay/open", json={"name": name}, headers=hdr(A))


def alt():
    return FLIGHT.t.get("alt")


def run(clock, seconds_, step=0.25):
    for _i in range(round(seconds_ / step)):
        clock.t += step
        REPLAY.tick()


def plays(client, clock, folder):
    """A good file still works afterwards."""
    put(folder, seconds(5), "20260101-130000_1.tlog")
    r = open_(client, "20260101-130000_1.tlog")
    assert r.status_code == 200
    do(client, "play"); run(clock, 3)
    assert alt() == 3
    do(client, "stop")


# ------------------------------------------------------------------ recording
@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(Vehicle, "_request_version", lambda self: None)
    probe = link.GuardedUdp("127.0.0.1", 0); port = probe.port_number; probe.close()
    p, v = Peer(port), Vehicle()

    def connect():
        import threading
        stop = threading.Event()

        def beat():
            while not stop.wait(0.1):
                p.tx(p.hb())
        th = threading.Thread(target=beat, daemon=True); th.start()
        v.connect(f"udpin:127.0.0.1:{port}", timeout=5)
        stop.set(); th.join()
        time.sleep(0.1)
        return v, p
    yield connect
    v.disconnect(); p.close()


def records(data):
    out, i = [], 0
    while i < len(data):
        n = data[i + 9] + 12
        out.append((struct.unpack(">Q", data[i:i + 8])[0], data[i + 8:i + 8 + n]))
        i += 8 + n
    return out


def test_recording_default_tlog_layout(live, folder):
    assert SETTINGS.get("record_telemetry") is True
    v, p = live()
    sent = [p.att(0.1), p.att(0.2), p.att(0.3)]
    before = time.time()
    for s in sent:
        p.tx(s)
    time.sleep(0.2)
    v.disconnect()
    (f,) = folder.glob("*.tlog")
    got = [r for r in records(f.read_bytes()) if r[1] in sent]
    assert [g[1] for g in got] == sent
    assert all(abs(t / 1e6 - before) < 1 for t, _p in got)


def test_recording_owner_only_read(live, folder):
    v, p = live()
    (f,) = folder.glob("*.tlog")
    assert_private(f)
    v.disconnect()
    assert_private(f)


def test_recording_disabled(live, folder):
    SETTINGS.force(record_telemetry=False)
    v, p = live()
    seen = []
    v.hooks.append(lambda m: seen.append(m.get_type()))
    p.tx(p.att(), p.att(), p.att())
    assert wait(lambda: seen.count("ATTITUDE") == 3)
    v.disconnect()
    assert list(folder.glob("*")) == []


@pytest.mark.parametrize("err", [errno.ENOSPC, errno.EIO])
def test_recording_write_failure_preserves_live_link(live, folder, err, monkeypatch):

    class Broken:
        def write(self, b): raise OSError(err, os.strerror(err))
        def flush(self): raise OSError(err, os.strerror(err))
        def close(self): pass

    def broken(fd, mode):
        os.close(fd)
        return Broken()
    with monkeypatch.context() as m:
        m.setattr(telemetry.os, "fdopen", broken)
        v, p = live()
    seen = []
    v.hooks.append(lambda m: m.get_type() == "ATTITUDE" and seen.append(round(m.roll, 1)))
    p.tx(p.att(0.1), p.att(0.2), p.att(0.3))
    assert wait(lambda: seen == [0.1, 0.2, 0.3])
    assert wait(lambda: v.recorder.status()["error"])
    p.received()
    v.conn.mav.command_long_send(1, 1, 511, 0, 0, 0, 0, 0, 0, 0, 0)
    time.sleep(0.05)
    assert [m.get_type() for m in p.received()].count("COMMAND_LONG") == 1


def test_global_recorder_is_used_by_the_vehicle():
    assert VEHICLE.recorder is RECORDER


# ------------------------------------------------------------------ playing
def test_replay_play_pause_resume(client, clock, folder):
    put(folder, seconds(30))
    assert open_(client).status_code == 200
    do(client, "play"); run(clock, 3)
    assert alt() == 3
    do(client, "pause"); pos = REPLAY.status()["position"]
    run(clock, 3)
    assert alt() == 3 and REPLAY.status()["position"] == pos
    do(client, "play"); run(clock, 1)
    assert alt() == 4


def test_replay_seek_updates_position(client, clock, folder):
    put(folder, seconds(30))
    open_(client)
    for target in (20, 5):
        assert do(client, "seek", target).status_code == 200
        assert alt() == target and REPLAY.status()["position"] == target and not REPLAY.status()["playing"]


@pytest.mark.parametrize("speed,wall", [(0.5, 40), (20, 1)])
def test_replay_speed_limits(client, clock, folder, speed, wall):
    put(folder, seconds(30))
    open_(client)
    assert do(client, "speed", speed).status_code == 200
    do(client, "play"); run(clock, wall, 0.05)
    assert abs(REPLAY.status()["position"] - 20) < 0.2


@pytest.mark.parametrize("speed", [0.49, 20.1, 0, -1])
def test_replay_speed_out_of_range(client, clock, folder, speed):
    put(folder, seconds(3)); open_(client)
    assert do(client, "speed", speed).status_code == 422


def test_replay_refused_with_live_vehicle(client, clock, folder):
    put(folder, seconds(30))
    with fake_vehicle(alt=77) as fv:
        assert open_(client).status_code == 409
        assert alt() == 77 and VEHICLE.conn is not None and fv.sent == [] and not REPLAY.active


def test_live_connection_stops_replay_first(client, clock, folder, monkeypatch):
    put(folder, seconds(30)); open_(client); do(client, "play"); run(clock, 2)
    seen = []

    def fake_connect(self, *a, **kw):
        seen.append((REPLAY.active, alt()))
        from app.vehicle import VehicleError
        raise VehicleError("no vehicle in this test")
    monkeypatch.setattr(Vehicle, "connect", fake_connect)
    client.post("/api/vehicle/connect", json={"url": "udpin:127.0.0.1:14999"}, headers=hdr(A))
    assert seen == [(False, None)]
    run(clock, 2)
    assert alt() is None


COMMANDS = [("/api/flight/arm", {"arm": True}), ("/api/flight/mode", {"mode": "RTL"}), ("/api/flight/takeoff", {"alt": 10.0}),
            ("/api/flight/goto", {"lat": 40.0, "lon": 30.0, "alt": 10.0}), ("/api/flight/command", {"command": 183, "params": [9.0, 1500.0]}),
            ("/api/flight/emergency-stop", {"confirm": "STOP"}), ("/api/vehicle/reboot", {}), ("/api/vehicle/refresh", {}),
            ("/api/vehicle/param", {"name": "X", "value": 1.0}), ("/api/flight/mission/start", {}),
            ("/api/vehicle/signing", {"enable": True, "confirm": True}), ("/api/flight/mission", {"items": []})]


def test_replay_blocks_all_transmission(client, clock, folder):
    e = Encoder(254, SOURCE_COMPONENT)
    put(folder, seconds(10) + rec(10, e.command_long(1, 1, 400, 0, 1, 0, 0, 0, 0, 0, 0)))
    open_(client)
    for step in (("play", None), ("pause", None), ("seek", 5), ("speed", 20), ("play", None)):
        do(client, *step); run(clock, 0.5)
        for path, body in COMMANDS:
            assert client.post(path, json=body, headers=hdr(A)).status_code == 409, path
        assert client.get("/api/flight/mission", headers=hdr(A)).status_code == 409        # a download also transmits
        st = client.get("/api/flight", headers=hdr(A)).json()
        assert st["replay"]["active"] is True and VEHICLE.conn is None        # nothing exists that could transmit


# ------------------------------------------------------------------ damaged files
def test_replay_truncated_final_record(client, clock, folder):
    e = Encoder()
    put(folder, rec(0, e.hb()) + rec(1, e.vfr_hud(0, 0, 0, 0, 7, 0)) + rec(2, e.vfr_hud(0, 0, 0, 0, 99, 0))[:-1])
    assert open_(client).status_code == 200
    do(client, "play"); run(clock, 4)
    assert REPLAY.status()["records"] == 2 and REPLAY.status()["ended"] and "99" not in str(FLIGHT.t)
    plays(client, clock, folder)


def test_replay_garbage_between_records(client, clock, folder):
    e = Encoder()
    put(folder, rec(0, e.hb()) + b"\xfd\x00\x01" + rec(1, e.global_position_int(1, 0, 0, 0, 9000, 0, 0, 0, 0)))
    assert open_(client).status_code == 200 and REPLAY.status()["records"] == 2
    do(client, "play"); run(clock, 2)
    assert alt() == 9
    plays(client, clock, folder)


def test_replay_backwards_timestamp(client, clock, folder):
    e = Encoder()
    gp = lambda a: e.global_position_int(1, 0, 0, 0, a * 1000, 0, 0, 0, 0)     # noqa: E731
    put(folder, rec(0, gp(1)) + rec(1, gp(2)) + rec(0.5, gp(3)))
    assert open_(client).status_code == 200
    do(client, "play"); run(clock, 2)
    assert alt() == 3 and REPLAY.status()["ended"]
    plays(client, clock, folder)


def test_a_lost_link_is_lost_in_the_replay_too(client, clock, folder):
    e = Encoder()
    put(folder, seconds(3) + rec(33, e.hb()) + rec(34, e.hb()))
    assert open_(client).status_code == 200
    do(client, "play"); run(clock, 3)
    look = lambda: {k: client.get("/api/flight", headers=hdr(A)).json()[k] for k in ("connected", "link_age_s")}     # noqa: E731
    assert look() == {"connected": True, "link_age_s": 1.0}
    run(clock, 10)
    assert look() == {"connected": False, "link_age_s": 11.0}
    run(clock, 20.5)
    assert look()["connected"] is True


@pytest.mark.parametrize("data", [b"", b"plain text, no packets in here " * 2 + b"xx"])
def test_replay_unusable_file(client, clock, folder, data):
    put(folder, data)
    assert open_(client).status_code == 422 and not REPLAY.active and FLIGHT.t.get("alt") is None
    plays(client, clock, folder)




def test_replay_filenames_confined_to_log_folder(client, clock, folder):
    outside = folder.parent / NAME
    outside.write_bytes(seconds(5, lambda i: 99))
    link_ = "20260101-140000_1.tlog"
    symlink(folder / link_, outside)
    for name in (f"../{NAME}", str(outside), link_, "..", "", "a\x00b"):
        assert open_(client, name).status_code in (404, 422), name
    assert link_ not in client.get("/api/replay/files", headers=hdr(A)).text
    plays(client, clock, folder)


def test_replay_uses_crc(client, clock, folder):
    e = Encoder()
    bad = bytearray(e.global_position_int(1, 0, 0, 0, 5000, 0, 0, 0, 0)); bad[12] ^= 0xFF
    put(folder, rec(0, e.hb()) + rec(1, bytes(bad)))
    open_(client)
    assert REPLAY.status()["records"] == 1
