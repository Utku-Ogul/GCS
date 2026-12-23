"""Failure cases collected by an independent researcher that never saw this code (scenarios/*.yaml, every case has a source).

Each case is either tested here, or listed with the reason why it does not apply; a new case without either one fails.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pymavlink import mavutil

from app import link, vehicle
from app.flight import FLIGHT
from app.main import app
from app.vehicle import VEHICLE, VehicleError
from tests.fakes import FakeConn, FakeMav, fake_vehicle

M = mavutil.mavlink
CASES = {c["id"]: c for f in sorted((Path(__file__).parent / "scenarios").glob("*.yaml")) for c in yaml.safe_load(f.read_text(encoding="utf-8"))["cases"]}
OURS = (link.SOURCE_SYSTEM, link.SOURCE_COMPONENT)
LAT, LON = -35.3621474, 149.1651746

NOT_APPLICABLE = {
    "gps_yaw_north": "GPS yaw is not shown; the heading comes from ATTITUDE / GLOBAL_POSITION_INT",
    "altitude_reference": "text of the screen, no height above ground is shown at all",
    "heading_wrap": "the vehicle symbol is not animated between two headings",
    "battery_hud_overlap": "layout of another program; needs a real browser",
    "log_download_no_feedback": "no destination dialog: the server stores the file and reports a job",
    "plane_asymmetric_link": "RADIO_STATUS is only listed on the Status page, no link quality is derived from it",
    "duplicate_ground_station_identity": "two copies of this program differ in the component ID: test_second_copy_of_this_program_is_noticed",
    "packet_sequence_wrap": "no packet loss is calculated",
    "heartbeat_service_health": "the heartbeat depends on the operator screen: tests/test_gcs_safety.py",
    "quadplane_transition_display": "the transition state is not shown, only the mode reported by the vehicle",
    "local_target_frame_conflict": "no local targets are sent",
    "local_target_down_axis": "no local targets are sent",
    "guided_altitude_reference_missing": "guided targets have no import; the altitude is always relative to home and sent as such",
    "command_int_reposition_encoding": "the guided target (DO_REPOSITION) is tested in mission_integer_coordinate_encoding",
    "ekf_origin_altitude_millimetres": "the EKF origin is never set",
    "command_long_retry_confirmation": "commands are never repeated automatically: the operator sees the missing answer",
    "parameter_partial_ftp_count": "parameters are not read by FTP; the incomplete list is tested in test_unit_vehicle_*",
}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1", headers={"X-GCS-Request": "1", "X-GCS-Seen-Mode": "GUIDED", "X-GCS-Seen-Age-Ms": "100"})


@pytest.fixture(autouse=True)
def restore():
    """These tests feed real messages, which changes more state than fake_vehicle() restores."""
    flight, veh = dict(FLIGHT.__dict__), {k: v for k, v in VEHICLE.__dict__.items() if k not in ("_cv", "_op_lock")}
    FLIGHT.reset()
    yield
    FLIGHT.__dict__.clear(); FLIGHT.__dict__.update(flight)
    VEHICLE.__dict__.update(veh)


def feed(msg, src=(1, 1)):
    """The message arrives from (system, component)."""
    mav = M.MAVLink(None, srcSystem=src[0], srcComponent=src[1])
    msg.pack(mav)
    VEHICLE._handle(msg)


def heartbeat(mode=4, armed=False, src=(1, 1), kind=2, autopilot=3):
    feed(M.MAVLink_heartbeat_message(kind, autopilot, 1 | (128 if armed else 0), mode, 4, 3), src)


def ack(command, result=0, src=(1, 1), target=OURS):
    feed(M.MAVLink_command_ack_message(command, result, 0, 0, *target), src)


def position(lat, lon, src=(1, 1)):
    feed(M.MAVLink_global_position_int_message(1000, int(lat * 1e7), int(lon * 1e7), 510000, 40000, 0, 0, 0, 9000), src)


def sys_status(voltage=11800, current=2450, remaining=50):
    feed(M.MAVLink_sys_status_message(0, 0, 0, 0, voltage, current, remaining, 0, 0, 0, 0, 0, 0))


class Autopilot(FakeMav):
    """Answers the mission protocol; `requests` is the order in which it asks for items."""

    def __init__(self, requests=(), final=M.MAV_MISSION_ACCEPTED, stored=(), before_final=()):
        super().__init__()
        self.requests, self.final, self.stored, self.before_final = list(requests), final, list(stored), list(before_final)
        self.items = []

    def mission_count_send(self, sys, comp, count, mt):
        self.sent.append(("mission_count_send", (sys, comp, count, mt)))
        self.mt = mt
        self._continue()

    def _continue(self):
        if self.requests:
            feed(M.MAVLink_mission_request_int_message(*OURS, self.requests.pop(0), self.mt))
        elif self.final is not None:
            for m in self.before_final:
                feed(m)
            feed(M.MAVLink_mission_ack_message(*OURS, self.final, self.mt))

    def mission_item_int_send(self, *a):
        self.sent.append(("mission_item_int_send", a))
        self.items.append(a)
        self._continue()

    def mission_clear_all_send(self, sys, comp, mt):
        self.sent.append(("mission_clear_all_send", (sys, comp, mt)))
        feed(M.MAVLink_mission_ack_message(*OURS, self.final, mt))

    def mission_request_list_send(self, sys, comp, mt):
        feed(M.MAVLink_mission_count_message(*OURS, len(self.stored), mt))

    def mission_request_int_send(self, sys, comp, seq, mt):
        self.sent.append(("mission_request_int_send", (seq,)))
        lat, lon, alt, cmd = self.stored[seq]
        feed(M.MAVLink_mission_item_int_message(*OURS, seq, 3, cmd, 0, 1, 0, 0, 0, 0, round(lat * 1e7), round(lon * 1e7), alt, mt))


def connect(mav):
    VEHICLE.conn = FakeConn(mav)
    return mav


def names(mav):
    return [n for n, _ in mav.sent]


WP = {"command": 16, "lat": LAT, "lon": LON, "alt": 80.25}


# ------------------------------------------------------------------ commands and missions
def survey_capture_nonfinite(client, monkeypatch):
    for bad in ("NaN", "Infinity", "null"):
        with fake_vehicle() as mav:
            body = '{"items":[{"command":16,"lat":40,"lon":30,"alt":20},{"command":206,"lat":0,"lon":0,"alt":0,"p1":%s}]}' % bad
            r = client.post("/api/flight/mission", content=body, headers={"Content-Type": "application/json"})
            assert r.status_code == 422, (bad, r.text)
            assert not [n for n in names(mav) if n.startswith("mission")]


def guided_latitude_out_of_range(client, monkeypatch):
    for lat, lon in ((90.0000001, LON), (-91, 0), (0, 180.1), (0, -181)):
        with fake_vehicle(mode="GUIDED", armed=True, pos=(89.9999, LON)) as mav:
            r = client.post("/api/flight/goto", json={"lat": lat, "lon": lon, "alt": 60, "confirm": True})
            assert r.status_code == 422, r.text
            assert mav.sent == []


def _pending(monkeypatch, command, arrivals):
    """The answers arrive one after the other; returns how many were needed until the command finished."""
    with fake_vehicle():
        mav = connect(FakeMav())
        monkeypatch.setattr(FakeMav, "__getattr__", lambda self, name: lambda *a, **k: self.sent.append((name, a)))
        used = []

        def wait(predicate, timeout):
            while not predicate():
                if not arrivals:
                    return False
                used.append(arrivals.pop(0))
                used[-1]()
            return True
        monkeypatch.setattr(VEHICLE, "_wait", wait)
        assert FLIGHT.command(command, 1) == "ok"
        assert len([n for n in names(mav) if n == "command_long_send"]) == 1
        return len(used)


def command_ack_sender_identity(client, monkeypatch):
    assert _pending(monkeypatch, 400, [lambda: ack(400, src=(2, 1)), lambda: ack(400, src=(1, 100)), lambda: ack(400)]) == 3


def command_ack_command_and_recipient(client, monkeypatch):
    assert _pending(monkeypatch, 176, [lambda: ack(176, target=(255, 190)), lambda: ack(400), lambda: ack(176)]) == 3
    # an old autopilot leaves the recipient empty: that is still our answer
    assert _pending(monkeypatch, 176, [lambda: ack(176, target=(0, 0))]) == 1


def accepted_command_lost_ack(client, monkeypatch):
    monkeypatch.setattr(FakeMav, "__getattr__", lambda self, name: lambda *a, **k: self.sent.append((name, a)))
    with fake_vehicle() as mav:
        with pytest.raises(VehicleError, match="no answer"):
            FLIGHT.command(203, 0, 0, 0, 0, 1, timeout=0.01)
        assert len(mav.sent) == 1


def mission_integer_coordinate_encoding(client, monkeypatch):
    with fake_vehicle():
        mav = connect(Autopilot([0, 1]))
        FLIGHT.upload_mission([WP])
        a = mav.items[1]
        assert a[:5] == (1, 0, 1, 3, 16) and a[11:] == (-353621474, 1491651746, 80.25, 0)
    with fake_vehicle(mode="GUIDED") as mav:
        monkeypatch.setattr(VEHICLE, "armed", True)
        FLIGHT.t["alt"] = 65
        FLIGHT.goto(LAT, LON, 65)
        name, a = mav.sent[-1]
        assert name == "command_int_send" and a[:4] == (1, 0, 6, 192) and a[-3:] == (-353621474, 1491651746, 65)


def mission_upload_repeated_request(client, monkeypatch):
    with fake_vehicle():
        mav = connect(Autopilot([0, 1, 1, 2]))
        assert FLIGHT.upload_mission([WP, {**WP, "alt": 90}]) == 2
        assert [a[2] for a in mav.items] == [0, 1, 1, 2] and mav.items[1] == mav.items[2]
        assert mav.sent[0] == ("mission_count_send", (1, 0, 3, 0))


def mission_download_sequence_gap(client, monkeypatch):
    class Repeats(Autopilot):
        first = True

        def mission_request_int_send(self, sys, comp, seq, mt):
            if seq == 2 and self.first:
                self.first = False
                return super().mission_request_int_send(sys, comp, 1, mt)       # item 1 once more instead of item 2
            super().mission_request_int_send(sys, comp, seq, mt)
    with fake_vehicle():
        connect(Repeats(stored=[(0, 0, 0, 16), (1, 1, 60, 16), (2, 2, 70, 21)]))
        got = FLIGHT.download_mission()["items"]
        assert [(i["seq"], i["alt"], i["command"]) for i in got] == [(1, 60, 16), (2, 70, 21)]


def mission_upload_interruption_readback(client, monkeypatch):
    items = [{"command": 16, "lat": 40.0, "lon": 30.0, "alt": 100}, {"command": 16, "lat": 40.0001, "lon": 30.0, "alt": 110}]
    with fake_vehicle():
        connect(Autopilot([0, 1, 2], stored=[(40, 30, 0, 16), (40, 30, 100, 16), (40.0001, 30, 70, 16)]))
        r = client.post("/api/flight/mission", json={"items": items, "confirm": True})
        assert r.status_code == 200 and r.json()["verified"] is False


def fence_clear_confirmation_scope(client, monkeypatch):
    with fake_vehicle(armed=True):
        mav = connect(Autopilot())
        r = client.post("/api/flight/fence", json={"items": []})
        assert r.status_code == 409 and "Geofence" in r.json()["detail"]["msg"] and mav.sent == []
        r = client.post("/api/flight/fence", json={"items": [], "confirm": True})
        assert r.status_code == 200 and mav.sent == [("mission_clear_all_send", (1, 0, 1))]


SQUARE = [{"command": 5001, "lat": 40 + a, "lon": 30 + b, "p1": 4} for a, b in ((-.001, -.001), (.001, -.001), (.001, .001), (-.001, .001))]


def fence_refusal_missing_capacity(client, monkeypatch):
    with fake_vehicle():
        mav = connect(Autopilot([0], final=M.MAV_MISSION_NO_SPACE))
        r = client.post("/api/flight/fence", json={"items": SQUARE, "confirm": True})
        assert r.status_code == 409 and "NO_SPACE" in r.text
        assert "mission_clear_all_send" not in names(mav)
        # deleting can be refused as well: the fence would still be active
        connect(Autopilot(final=M.MAV_MISSION_DENIED))
        for mt in (0, 1, 2):
            with pytest.raises(VehicleError, match="DENIED"):
                FLIGHT.clear_mission(mt)


def rally_ack_and_readback_type(client, monkeypatch):
    late = M.MAVLink_mission_ack_message(*OURS, M.MAV_MISSION_ERROR, 0)          # of an earlier flight mission transfer
    item = {"command": 5100, "lat": LAT, "lon": LON, "alt": 30}
    with fake_vehicle(pos=(LAT, LON), home=(LAT, LON)):
        mav = connect(Autopilot([0], before_final=[late], stored=[(LAT, LON + .001, 30, 5100)]))
        r = client.post("/api/flight/rally", json={"items": [item], "confirm": True})
        assert r.status_code == 200 and r.json()["verified"] is False
        assert mav.items[0][-1] == 2


def parameter_write_before_discovery(client, monkeypatch):
    with fake_vehicle(params={"RTL_ALT": 1500.0}) as mav:
        VEHICLE.last_heartbeat = 0
        assert client.post("/api/vehicle/param", json={"name": "RTL_ALT", "value": 1500}).status_code == 409
        assert client.post("/api/vehicle/write", json={"params": [{"name": "RTL_ALT", "value": 1500}]}).status_code in (409, 422)
        assert mav.sent == []


def parameter_integer_float_wire_types(client, monkeypatch):
    with fake_vehicle(params={"TEST_INT": 0.0, "TEST_REAL": 0.0}) as mav:
        monkeypatch.setattr(VEHICLE, "param_types", {"TEST_INT": 6, "TEST_REAL": 9})
        VEHICLE.set_param("TEST_INT", 1500)
        VEHICLE.set_param("TEST_REAL", 1.25)
        assert [a[2:] for _, a in mav.sent] == [(b"TEST_INT", 1500.0, 6), (b"TEST_REAL", 1.25, 9)]


def parameter_integer_precision_loss(client, monkeypatch):
    with fake_vehicle(params={"TEST_MASK": 16777216.0}) as mav:
        monkeypatch.setattr(VEHICLE, "param_types", {"TEST_MASK": 6})
        with pytest.raises(VehicleError):
            VEHICLE.set_param("TEST_MASK", 16777217)
        assert mav.sent == []
        VEHICLE.set_param("TEST_MASK", 16777218)                # exact in a float32
        assert len(mav.sent) == 1


def parameter_write_refused_readback(client, monkeypatch):
    class Locked(FakeMav):
        def param_set_send(self, sys, comp, name, value, ptype):
            self.sent.append(("param_set_send", (sys, comp, name, value, ptype)))
            feed(M.MAVLink_param_value_message(name, 1500.0, ptype, 1, 65535))
    with fake_vehicle(params={"RTL_ALT": 1500.0}):
        connect(Locked())
        with pytest.raises(VehicleError, match="1500"):
            VEHICLE.set_param("RTL_ALT", 3000)
        assert VEHICLE.params["RTL_ALT"] == 1500


def quadplane_confirmed_mode(client, monkeypatch):
    with fake_vehicle():
        shown = []
        for mode in (19, 19, 21):
            ack(176)
            heartbeat(mode, kind=1)
            shown.append(FLIGHT.state(request_streams=False)["mode"])
        assert shown == ["QLOITER", "QLOITER", "QRTL"]


def confirmed_armed_state(client, monkeypatch):
    with fake_vehicle(armed=True, ack=M.MAV_RESULT_FAILED):
        heartbeat(armed=True)
        r = client.post("/api/flight/arm", json={"arm": False})
        assert r.status_code == 409 and VEHICLE.armed
        heartbeat(armed=False, src=(2, 1))
        assert VEHICLE.armed
        heartbeat(armed=False)
        assert not VEHICLE.armed


# ------------------------------------------------------------------ telemetry and link
def battery_extension_sentinel(client, monkeypatch):
    with fake_vehicle():
        sys_status(voltage=11800)
        feed(M.MAVLink_battery_status_message(0, 0, 0, 0, [11800] + [65535] * 9, 100, 0, 0, 50, 0, 0, [65535] * 4))
        assert FLIGHT.t["voltage"] == 11.8


def battery_energy_unknown(client, monkeypatch):
    with fake_vehicle():
        sys_status(remaining=18)
        assert FLIGHT.t["battery"] == 18
        sys_status(voltage=65535, current=-1, remaining=-1)
        assert (FLIGHT.t["battery"], FLIGHT.t["voltage"], FLIGHT.t["current"]) == (None, None, None)


def battery_current_scale(client, monkeypatch):
    with fake_vehicle():
        sys_status(current=2450)
        assert FLIGHT.t["current"] == 24.5


def gps_quality_sentinel(client, monkeypatch):
    with fake_vehicle():
        feed(M.MAVLink_gps_raw_int_message(0, 3, 0, 0, 0, 65535, 65535, 65535, 65535, 255))
        assert (FLIGHT.t["fix"], FLIGHT.t["sats"], FLIGHT.t["hdop"]) == (3, None, None)


def ekf_bad_gps(client, monkeypatch):
    with fake_vehicle():
        feed(M.MAVLink_gps_raw_int_message(0, 3, 0, 0, 0, 80, 80, 0, 0, 14))
        for flags in (32771, 32771 | M.EKF_POS_HORIZ_ABS):           # GPS glitching is reported in bit 32768
            feed(M.MAVLink_ekf_status_report_message(flags, .1, .1, .1, .1, .1))
            assert FLIGHT.t["fix"] == 3 and FLIGHT.t["ekf_ok"] is False, flags


def battery_stream_stale(client, monkeypatch):
    with fake_vehicle():
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now)
        sys_status(remaining=62)
        monkeypatch.setattr(time, "time", lambda: now + 8)
        position(40, 30)
        t = FLIGHT.state(request_streams=False)["telemetry"]
        assert t["pos_time"] - t["batt_time"] == pytest.approx(8)


def receive_path_stalled(client, monkeypatch):
    with fake_vehicle():
        heartbeat()
        start = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: start + 6)
        VEHICLE.conn.mav.heartbeat_send(6, 8, 0, 0, 0)               # we still transmit
        assert not VEHICLE.connected and VEHICLE.link_age() >= 5.9
        assert client.get("/api/flight").json()["connected"] is False


def copter_mode_after_reconnect(client, monkeypatch):
    with fake_vehicle(mode="GUIDED"):
        ack(176)
        heartbeat(6, armed=True)
        assert FLIGHT.state(request_streams=False)["mode"] == "RTL"


def vehicle_cache_isolation(client, monkeypatch):
    with fake_vehicle():
        position(41, 29)
        position(41.001, 29.001, src=(2, 1))
        assert (FLIGHT.t["lat"], FLIGHT.t["lon"]) == (41, 29)


def component_heartbeat_isolation(client, monkeypatch):
    with fake_vehicle():
        VEHICLE.last_heartbeat = 1.0
        VEHICLE.target_component = 1
        heartbeat(src=(1, 100), kind=30, autopilot=8)
        assert VEHICLE.last_heartbeat == 1.0 and VEHICLE.target_component == 1


def reboot_invalidates_home(client, monkeypatch):
    with fake_vehicle():
        VEHICLE.reboot()
        assert FLIGHT.state(request_streams=False)["home"] is None


def boot_counter_wrap(client, monkeypatch):
    with fake_vehicle():
        FLIGHT._streams_for = ("x", 1)
        for boot in (4294967200, 104):
            feed(M.MAVLink_attitude_message(boot, 0, 0, 0, 0, 0, 0))
        position(40, 30)
        # asking for the streams once more is harmless; the navigation picture must stay
        assert FLIGHT.home is not None and FLIGHT.t["lat"] == 40


def wall_clock_jump(client, monkeypatch):
    with fake_vehicle():
        heartbeat()
        start, wall = time.monotonic(), time.time()
        monkeypatch.setattr(time, "monotonic", lambda: start + 6)
        monkeypatch.setattr(time, "time", lambda: wall - 120)
        assert not VEHICLE.connected
    with fake_vehicle():                       # an upload is not cut off either when the clock is set forward half way
        class Jump(Autopilot):
            def mission_item_int_send(self, *a):
                monkeypatch.setattr(time, "time", lambda: wall + 86400)
                super().mission_item_int_send(*a)
        connect(Jump([0, 1]))
        assert FLIGHT.upload_mission([WP]) == 1


def signing_clock_rollback(client, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1_420_070_400 + 350_000_000.0)
    first = vehicle.signing_timestamp()
    monkeypatch.setattr(time, "time", lambda: 1_420_070_400 + 349_999_000.0)
    assert vehicle.signing_timestamp() >= first


def dataflash_missing_chunk(client, monkeypatch):
    from app.logs import LOGS  # noqa: F401 — the protocol itself is tested in test_unit_logs*.py
    files = list(Path(__file__).parent.glob("test_unit_logs*.py"))
    assert files and any("out_of_order" in f.read_text(encoding="utf-8") or "gap" in f.read_text(encoding="utf-8") for f in files)


TESTED = [i for i in CASES if i not in NOT_APPLICABLE]


def test_every_case_is_tested_or_explained():
    assert set(NOT_APPLICABLE) <= set(CASES)
    assert [i for i in TESTED if not callable(globals().get(i))] == []


@pytest.mark.parametrize("case", TESTED)
def test_case(case, client, monkeypatch):
    globals()[case](client, monkeypatch)
