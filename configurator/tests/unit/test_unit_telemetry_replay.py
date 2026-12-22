"""app/telemetry.py: playback. A recording must never be mixed with, mistaken for, or sent to a live vehicle."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pymavlink.dialects.v20 import ardupilotmega as v2

from app import telemetry
from app.adsb import TRAFFIC
from app.flight import FLIGHT
from app.logs import LOGS
from app.settings import SETTINGS
from app.telemetry import RECORDER, Replay, TlogError
from app.vehicle import VEHICLE
from fakes import fake_vehicle
from test_unit_telemetry_recording import T0, heartbeat, hud, packer, rec

NAME = "a.tlog"


def pack(cls, *a, system=1, component=1):
    return bytes(getattr(v2, f"MAVLink_{cls}_message")(*a).pack(packer(v2, system, component)))


def text(s, system=1):
    return pack("statustext", 6, s.encode(), system=system)


def param(name, value, i=0, n=1):
    return pack("param_value", name.encode(), value, 9, n, i)


def flight(n=10):
    """One second per record pair: heartbeat (armed from second 3 on) and altitude = second."""
    return b"".join(rec(i, heartbeat(armed=i >= 3)) + rec(i, hud(i)) for i in range(n))


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    d = tmp_path / "telemetry"
    d.mkdir()
    monkeypatch.setattr(telemetry, "TLOG_DIR", d)
    monkeypatch.setattr(LOGS, "entries", {})
    monkeypatch.setattr(VEHICLE, "hooks", [FLIGHT.handle, LOGS.handle, TRAFFIC.handle])      # as app.main does it
    return d


@pytest.fixture
def clock():
    return SimpleNamespace(t=1000.0)


@pytest.fixture
def replay(clock):
    assert VEHICLE.conn is None
    r = Replay()
    r.clock, r.threaded = (lambda: clock.t), False
    yield r
    r.stop()
    Replay._reset_state()


def load(replay, folder, data, name=NAME):
    (folder / name).write_bytes(data)
    replay.open(name)
    return replay


def go(replay, clock, seconds, steps=1):
    for _i in range(steps):
        clock.t += seconds / steps
        replay.tick()


def shown():
    return FLIGHT.raw.get("VFR_HUD", {}).get("alt")


# ================================================================= opening
def test_open_shows_the_first_moment_and_waits(replay, folder, clock):
    load(replay, folder, flight())
    assert replay.status() == {"active": True, "file": NAME, "playing": False, "ended": False, "position": 0, "duration": 9, "speed": 1.0,
                               "records": 20, "time": T0 / 1e6}
    assert shown() == 0
    go(replay, clock, 5)
    assert shown() == 0 and replay.status()["position"] == 0


@pytest.mark.parametrize("data,code", [(b"", 422), (b"x" * 500, 422), (rec(0, hud(1))[:-1], 422)])
def test_useless_file(replay, folder, data, code):
    with pytest.raises(TlogError) as e:
        load(replay, folder, data)
    assert e.value.code == code and replay.status() is None


def test_missing_file(replay):
    with pytest.raises(TlogError) as e:
        replay.open("none.tlog")
    assert e.value.code == 404 and replay.status() is None


@pytest.mark.parametrize("limit_delta,ok", [(0, True), (-1, False)])
def test_size_limit_is_checked_before_reading(replay, folder, monkeypatch, limit_delta, ok):
    data = flight(2)
    (folder / NAME).write_bytes(data)
    monkeypatch.setattr(telemetry, "MAX_FILE_BYTES", len(data) + limit_delta)
    if ok:
        replay.open(NAME)
        assert replay.active
        return
    monkeypatch.setattr(Path, "read_bytes", lambda p: pytest.fail("a huge file must not be read"))
    with pytest.raises(TlogError) as e:
        replay.open(NAME)
    assert e.value.code == 422


@pytest.mark.parametrize("err", [PermissionError(13, "Permission denied"), FileNotFoundError(2, "deleted meanwhile"), OSError(5, "I/O error")])
def test_unreadable_file_gives_a_readable_error(replay, folder, monkeypatch, err):
    (folder / NAME).write_bytes(flight(2))

    def fail(p):
        raise err
    monkeypatch.setattr(Path, "read_bytes", fail)
    with pytest.raises(TlogError):
        replay.open(NAME)


def test_failed_open_keeps_the_current_playback(replay, folder, clock):
    load(replay, folder, flight())
    replay.play(); go(replay, clock, 4)
    (folder / "bad.tlog").write_bytes(b"rubbish" * 50)
    for name in ("bad.tlog", "none.tlog", "../x.tlog"):
        with pytest.raises(TlogError):
            replay.open(name)
    go(replay, clock, 1)
    assert replay.status()["file"] == NAME and shown() == 5


def test_second_recording_replaces_the_first_completely(replay, folder, clock):
    load(replay, folder, rec(0, heartbeat(armed=True)) + rec(0, param("OLD_PARAM", 1)) + rec(0, text("old")))
    replay.set_speed(5); replay.play()
    load(replay, folder, rec(0, heartbeat(system=2)) + rec(3, hud(1, system=2)), "b.tlog")
    s = replay.status()
    assert (s["file"], s["speed"], s["playing"], s["duration"]) == ("b.tlog", 1.0, False, 3)
    assert VEHICLE.target_system == 2 and not VEHICLE.armed and VEHICLE.params == {} and FLIGHT.messages == []


# ================================================================= which vehicle
def test_first_autopilot_is_followed_not_the_gcs_or_a_gimbal(replay, folder):
    load(replay, folder, rec(0, heartbeat(system=255, autopilot=8)) + rec(0, heartbeat(system=9, autopilot=8)) + rec(0, hud(99, system=9))
         + rec(0, heartbeat(system=4)) + rec(0, hud(5, system=4)) + rec(0, heartbeat(system=6, armed=True)) + rec(0, hud(77, system=6)))
    assert VEHICLE.target_system == 4 and shown() == 5 and not VEHICLE.armed


def test_recording_without_heartbeat_uses_the_first_sender(replay, folder):
    load(replay, folder, rec(0, hud(5, system=4)) + rec(0, hud(8, system=6)))
    assert VEHICLE.target_system == 4 and shown() == 5


def test_mavlink1_recording(replay, folder):
    from pymavlink.dialects.v10 import ardupilotmega as v1
    load(replay, folder, rec(0, heartbeat(system=255, autopilot=8)) + rec(0, heartbeat(v1, 3, armed=True)) + rec(0, hud(12, v1, 3)))
    assert VEHICLE.target_system == 3 and VEHICLE.armed and shown() == 12


# ================================================================= time
def test_play_follows_the_clock(replay, folder, clock):
    load(replay, folder, flight())
    replay.play()
    for want in (1, 2, 3, 4):
        go(replay, clock, 1, steps=4)
        assert shown() == want
        assert VEHICLE.armed is (want >= 3)
    assert replay.status()["position"] == pytest.approx(4)
    assert replay.status()["time"] == pytest.approx(T0 / 1e6 + 4)


def test_record_appears_exactly_at_its_time(replay, folder, clock):
    load(replay, folder, flight())
    replay.play()
    go(replay, clock, 0.99)
    assert shown() == 0
    go(replay, clock, 0.01)
    assert shown() == 1


@pytest.mark.parametrize("speed", [0.5, 1, 2, 7.5, 20])
def test_speed_scales_time(replay, folder, clock, speed):
    load(replay, folder, flight(100))
    replay.set_speed(speed); replay.play()
    go(replay, clock, 2, steps=8)
    assert replay.position == pytest.approx(2 * speed) and shown() == int(2 * speed)


@pytest.mark.parametrize("speed", [0.499, 20.001, 0, -1, float("nan"), float("inf"), float("-inf")])
def test_refused_speed_changes_nothing(replay, folder, clock, speed):
    load(replay, folder, flight())
    replay.set_speed(2)
    with pytest.raises(TlogError) as e:
        replay.set_speed(speed)
    assert e.value.code == 422 and replay.status()["speed"] == 2


def test_pause_does_not_catch_up_later(replay, folder, clock):
    load(replay, folder, flight())
    replay.play(); go(replay, clock, 2)
    replay.pause(); go(replay, clock, 100)
    assert replay.status()["position"] == 2 and shown() == 2
    clock.t += 50                                      # no tick between: play() starts from now
    replay.play(); go(replay, clock, 1)
    assert replay.status()["position"] == 3 and shown() == 3


def test_clock_that_goes_backwards_does_not_rewind(replay, folder, clock):
    load(replay, folder, flight())
    replay.play(); go(replay, clock, 3)
    go(replay, clock, -2)
    assert replay.position == 3
    go(replay, clock, 1)
    assert replay.position == 4


def test_end_stops_once_and_play_starts_again(replay, folder, clock):
    load(replay, folder, flight(5))
    replay.play(); go(replay, clock, 1000)
    s = replay.status()
    assert (s["position"], s["playing"], s["ended"]) == (4, False, True) and shown() == 4 and VEHICLE.armed
    go(replay, clock, 10)
    assert replay.status() == s
    replay.play()
    s = replay.status()
    assert (s["position"], s["playing"], s["ended"]) == (0, True, False) and shown() == 0 and not VEHICLE.armed
    go(replay, clock, 1)
    assert shown() == 1


def test_recording_with_a_single_record(replay, folder, clock):
    load(replay, folder, rec(0, heartbeat()))
    assert replay.status()["duration"] == 0
    replay.play(); go(replay, clock, 0.1)
    assert replay.status()["ended"] is True


# ================================================================= seeking
@pytest.mark.parametrize("to,pos,alt", [(0, 0, 0), (4, 4, 4), (4.5, 4.5, 4), (3.999, 3.999, 3), (9, 9, 9), (99, 9, 9), (-5, 0, 0),
                                        (float("inf"), 9, 9), (float("-inf"), 0, 0), (float("nan"), 0, 0)])
def test_seek(replay, folder, to, pos, alt):
    load(replay, folder, flight())
    replay.seek(to)
    s = replay.status()
    assert s["position"] == pytest.approx(pos, abs=0.01) and shown() == alt
    assert VEHICLE.armed is (alt >= 3) and s["ended"] is False


def test_seek_back_forgets_the_future(replay, folder, clock):
    load(replay, folder, rec(0, heartbeat()) + rec(1, text("one")) + rec(1, param("A", 1)) + rec(5, text("five")) + rec(5, param("B", 5))
         + rec(5, param("A", 2)) + rec(6, heartbeat(armed=True)) + rec(9, heartbeat()))
    replay.seek(7)
    assert [m["text"] for m in FLIGHT.messages] == ["one", "five"] and VEHICLE.params == {"A": 2, "B": 5} and VEHICLE.armed
    replay.seek(2)
    assert [m["text"] for m in FLIGHT.messages] == ["one"] and VEHICLE.params == {"A": 1} and not VEHICLE.armed


def test_seek_keeps_playing_or_paused_and_no_record_twice(replay, folder, clock):
    load(replay, folder, rec(0, heartbeat()) + b"".join(rec(i, text(str(i))) for i in range(10)))
    replay.seek(4)
    assert replay.status()["playing"] is False
    replay.play()
    replay.seek(5)
    assert replay.status()["playing"] is True
    go(replay, clock, 2)
    assert [m["text"] for m in FLIGHT.messages] == [str(i) for i in range(8)]


def test_seek_limits_old_texts_but_keeps_all_parameters(replay, folder):
    n = 60
    load(replay, folder, rec(0, heartbeat()) + b"".join(rec(1, text(f"m{i}")) + rec(1, param(f"P{i}", i, i, n)) for i in range(n))
         + rec(2, heartbeat()))
    replay.seek(2)
    assert [m["text"] for m in FLIGHT.messages] == [f"m{i}" for i in range(20, 60)]
    assert VEHICLE.params == {f"P{i}": i for i in range(n)}


def test_seek_keeps_all_traffic(replay, folder):
    SETTINGS.force(adsb=True)
    load(replay, folder, rec(0, heartbeat()) + b"".join(rec(1, pack("adsb_vehicle", i, 0, 0, 0, 0, 0, 0, 0, b"", 0, 0, 1, 0)) for i in range(30))
         + rec(2, heartbeat()))
    replay.seek(2)
    assert {a["icao"] for a in TRAFFIC.state({})["aircraft"]} == set(range(30))
    replay.seek(0)
    assert TRAFFIC.state({})["aircraft"] == []


def test_seek_does_not_bring_back_expired_traffic(replay, folder):
    SETTINGS.force(adsb=True)
    load(replay, folder, rec(0, heartbeat()) + rec(1, pack("adsb_vehicle", 7, 0, 0, 0, 0, 0, 0, 0, b"", 0, 0, 1, 0)) + rec(600, heartbeat()))
    for to, age in ((1, 0), (6, 5), (21, 20), (31, None), (600, None)):
        replay.seek(to)
        s = TRAFFIC.state({"lat": 0.0, "lon": 0.0})
        assert [round(a["age"]) for a in s["aircraft"]] == ([] if age is None else [age])
        assert [a["alert"] for a in s["aircraft"]] == ([] if age is None else ["critical" if age < 10 else None])
        assert s["receiving"] is (age is not None)


def test_seek_keeps_the_autopilot_heartbeat_next_to_other_components(replay, folder):
    load(replay, folder, rec(0, heartbeat(armed=True)) + rec(0.5, heartbeat(component=154, autopilot=8)) + rec(1, hud(3)) + rec(1.4, hud(4)))
    assert VEHICLE.armed
    replay.seek(1)
    assert VEHICLE.armed and FLIGHT.mode is not None


def test_recorded_time_is_used_for_messages(replay, folder):
    load(replay, folder, rec(0, heartbeat()) + rec(2, text("hello")) + rec(3, hud(1)))
    replay.seek(3)
    assert FLIGHT.messages[0]["t"] == pytest.approx(T0 / 1e6 + 2)


# ================================================================= isolation from a live vehicle
def test_refused_while_a_link_is_open(replay, folder):
    (folder / NAME).write_bytes(flight())
    with fake_vehicle(armed=True) as fv:
        params = dict(VEHICLE.params)
        with pytest.raises(TlogError) as e:
            replay.open(NAME)
        assert e.value.code == 409 and replay.status() is None
        assert VEHICLE.armed and VEHICLE.params == params and FLIGHT.mode == "LOITER" and fv.sent == []


def test_refused_even_if_the_live_link_is_silent(replay, folder):
    (folder / NAME).write_bytes(flight())
    with fake_vehicle():
        VEHICLE.last_heartbeat = time.monotonic() - 100
        assert not VEHICLE.connected
        with pytest.raises(TlogError):
            replay.open(NAME)


def test_playback_is_never_connected_and_never_recorded(replay, folder, clock, monkeypatch):
    monkeypatch.setattr(RECORDER, "put", lambda p: pytest.fail("a playback must not be recorded"))
    load(replay, folder, flight())
    replay.play(); go(replay, clock, 5, 5)
    replay.seek(2)
    assert VEHICLE.conn is None and VEHICLE.connected is False and VEHICLE.status()["connected"] is False
    assert len(list(folder.iterdir())) == 1


def test_recorded_requests_get_no_answer(replay, folder, clock):
    """Packets that make a live GCS or vehicle react are only data."""
    load(replay, folder, rec(0, heartbeat()) + rec(1, pack("command_long", 255, 190, 400, 0, 1, 0, 0, 0, 0, 0, 0))
         + rec(1, pack("mission_request_int", 255, 190, 0, 0)) + rec(1, pack("ping", 1, 1, 0, 0)) + rec(2, hud(1)))
    replay.play(); go(replay, clock, 3)
    assert VEHICLE.conn is None and not VEHICLE.armed and replay.status()["ended"]


def test_stop_clears_the_recorded_vehicle(replay, folder, clock):
    load(replay, folder, flight() + rec(9, param("A", 1)))
    replay.seek(9)
    assert VEHICLE.armed and VEHICLE.params
    replay.stop()
    assert replay.status() is None and not replay.active
    assert not VEHICLE.armed and VEHICLE.params == {} and VEHICLE.target_system == 0 and FLIGHT.mode is None and FLIGHT.raw == {}
    go(replay, clock, 5)
    assert FLIGHT.raw == {}


def test_stop_without_a_playback_leaves_a_live_vehicle_alone(replay):
    with fake_vehicle(armed=True):
        before = (VEHICLE.armed, dict(VEHICLE.params), VEHICLE.target_system, FLIGHT.mode, dict(FLIGHT.t))
        replay.stop(); replay.tick()
        assert (VEHICLE.armed, dict(VEHICLE.params), VEHICLE.target_system, FLIGHT.mode, dict(FLIGHT.t)) == before


def test_vehicle_that_connects_while_the_file_is_read_wins(replay, folder, monkeypatch):
    (folder / NAME).write_bytes(flight())
    real = telemetry.index
    with fake_vehicle(armed=True):
        live, VEHICLE.conn = VEHICLE.conn, None

        def slow(data):
            out = real(data)
            VEHICLE.conn = live                       # the operator pressed Connect in the meantime
            return out
        monkeypatch.setattr(telemetry, "index", slow)
        with pytest.raises(TlogError) as e:
            replay.open(NAME)
        assert e.value.code == 409
        assert not replay.active and VEHICLE.armed and VEHICLE.params


@pytest.mark.parametrize("use", [lambda r: r.tick(), lambda r: r.play(), lambda r: r.seek(1)])
def test_playback_gives_way_to_a_link_that_was_being_opened(replay, folder, use):
    load(replay, folder, flight() + rec(9, param("REC", 1)))
    replay.seek(9)
    with fake_vehicle():
        VEHICLE.params, VEHICLE.armed, VEHICLE.target_system = {"REC": 1}, True, 1       # what the recording left behind
        try:
            use(replay)
        except TlogError as e:
            assert e.code == 409
        assert replay.status() is None and VEHICLE.conn is not None
        assert VEHICLE.params == {} and not VEHICLE.armed and VEHICLE.target_system == 0      # the next heartbeat fills it


@pytest.mark.parametrize("use", [lambda r: r.play(), lambda r: r.seek(1)])
def test_play_and_seek_need_a_recording(replay, use):
    with pytest.raises(TlogError) as e:
        use(replay)
    assert e.value.code == 409 and replay.active is False and replay.playing is False


def test_recorded_log_list_does_not_survive_the_playback(replay, folder):
    load(replay, folder, rec(0, heartbeat()) + rec(0, pack("log_entry", 5, 1, 5, 1_700_000_000, 9000)))
    replay.stop()
    assert LOGS.entries == {}


# ================================================================= robustness
def test_undecodable_packet_is_left_out(replay, folder, clock, monkeypatch):
    load(replay, folder, flight(5))
    real = v2.MAVLink.decode

    def decode(self, buf, *a):
        if bytes(buf) == hud(2):
            raise v2.MAVError("damaged")
        return real(self, buf, *a)
    monkeypatch.setattr(telemetry.M.MAVLink, "decode", decode)
    replay.play(); go(replay, clock, 2)
    assert shown() == 1
    go(replay, clock, 1)
    assert shown() == 3


@pytest.mark.parametrize("act", ["pause", "tick", "stop", "status"])
def test_controls_without_a_recording(replay, act):
    getattr(replay, act)()
    assert replay.status() is None and VEHICLE.conn is None


def test_file_starting_with_damage_takes_its_time_from_the_first_packet(replay, folder):
    load(replay, folder, b"\0" * 77 + rec(12, heartbeat()) + rec(13, hud(1)))
    assert replay.status()["time"] == pytest.approx(T0 / 1e6 + 12)


def test_background_thread_plays_and_ends(folder):
    r = Replay()
    seen = threading.Event()
    r.clock = lambda c=[1000.0]: c.__setitem__(0, c[0] + 1) or c[0]
    real = r.tick

    def tick():
        real()
        if r.ended:
            seen.set()
    r.tick = tick
    try:
        load(r, folder, flight(5))
        th = r._thread
        assert th.is_alive() and th.daemon
        r.play()
        assert seen.wait(5) and shown() == 4
    finally:
        r.stop()
    assert not th.is_alive() and r._thread is None
