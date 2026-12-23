"""Real flights in the simulator (GCS_SITL=1): build -> parameters written -> reboot -> takeoff, the same way the screen does it.
Uses a simulator from GCS_SITL_DIR, from external/ardupilot or one that was downloaded before."""
import os
import socket
import time

import pytest
from fastapi.testclient import TestClient
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

from app import main, simulator as sim, vehicle
from app.safety import PRESENCE
from app.settings import SETTINGS

pytestmark = pytest.mark.skipif(os.environ.get("GCS_SITL") != "1", reason="needs the ArduPilot simulator: GCS_SITL=1")
HEAD = {"X-GCS-Request": "1", "X-GCS-Client": "a" * 32}
ESC = {"protocol": "dshot600", "firmware": "blheli32"}
MOTORS = [{"angle": a, "dist": 1, "dir": d} for a, d in ((40, "ccw"), (140, "cw"), (220, "ccw"), (320, "cw"))]
AIRFRAMES = {
    "quad_x": ({"frame": [{"frame_class": 1, "frame_type": 1, "auw_g": 1800, "wheelbase_mm": 450}]}, 10, 4),
    "hexa_shifted": ({"frame": [{"frame_class": 2, "frame_type": 1, "auw_g": 3500, "wheelbase_mm": 690, "motor_output_start": 9}]}, 13, 6),
    "octa_x": ({"frame": [{"frame_class": 3, "frame_type": 1, "auw_g": 6000, "wheelbase_mm": 1000}]}, 15, 6),
    "custom": ({"frame": [{"frame_class": 15, "auw_g": 1800, "wheelbase_mm": 450, "motors": MOTORS}]}, 10, 4),
    "h_frame": ({"frame": [{"frame_class": 1, "frame_type": 3, "auw_g": 1800, "wheelbase_mm": 450}]}, 10, 4),
    "y6b": ({"frame": [{"frame_class": 5, "frame_type": 10, "auw_g": 2500, "wheelbase_mm": 600}]}, 11, 4),
    "x8_clockwise": ({"frame": [{"frame_class": 4, "frame_type": 14, "auw_g": 3500, "wheelbase_mm": 600}]}, 12, 6),
    "quadplane": ({"vtol_frame": [{"auw_g": 4500}]}, 15, 6),
    "tilt_tricopter": ({"vtol_frame": [{"lift_layout": "tri", "transition": "tilt_front_vectored", "auw_g": 1500, "lift_outputs": "8,7,9",
                                        "out_tilt_1": 5, "out_tilt_2": 6}]}, 7, 4),
}


def wait(check, seconds, watched=True):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if watched:
            PRESENCE.seen()
        got = check()
        if got:
            return got
        time.sleep(0.2)
    return None


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def station(tmp_path, monkeypatch):
    """station(vehicle kind) -> client; the simulator keeps its files in a temporary folder and is stopped at the end."""
    def make(kind):
        program = sim.find_program(kind)
        if program is None:
            pytest.fail("no simulator on this computer: a skipped flight must not look like a successful one")
        monkeypatch.setenv("GCS_SITL_DIR", str(program.parent))
        monkeypatch.setenv("GCS_DATA_DIR", str(tmp_path / "Yer \u0130stasyonu \u00e7\u011f\u0131\u015f"))      # a user name with a space and Turkish letters
        monkeypatch.setattr(vehicle, "BACKUP_DIR", tmp_path / "backups")
        return client
    client = TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), headers=HEAD)
    yield make
    client.post("/api/simulator/stop")
    assert not main.SIM.running


def press(c, path, body):
    """Like a button: with the mode the operator sees."""
    return c.post(path, json=body, headers={"X-GCS-Seen-Mode": main.FLIGHT.mode or "", "X-GCS-Seen-Age-Ms": "100"})


def start(c, body):
    ok(c.post("/api/simulator/start", json=body))
    assert wait(lambda: main.SIM.phase in ("running", "failed"), 40) and main.SIM.phase == "running", main.SIM.status()


def spoof(name):
    """An unsigned PARAM_VALUE from another program on this computer that claims to be the vehicle."""
    pkt = mavlink2.MAVLink(None, srcSystem=sim.SYSID, srcComponent=1).param_value_encode(name, 0.0, 2, main.VEHICLE.param_count, 65535).pack(
        mavlink2.MAVLink(None, srcSystem=sim.SYSID, srcComponent=1))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _i in range(3):
            s.sendto(pkt, ("127.0.0.1", int(main.SIM.url.rsplit(":", 1)[1])))
            time.sleep(0.1)
    time.sleep(0.5)
    return name.decode() in main.VEHICLE.params


def test_forged_packets(station, monkeypatch):
    """Without protection the forged packet is believed; the source lock stops it, and so does signing alone."""
    c = station("copter")
    monkeypatch.setitem(SETTINGS._values, "source_lock", False)
    start(c, {})
    assert spoof(b"ZZ_SPOOF_A"), "not seen even without protection: the test is wrong"
    SETTINGS._values["source_lock"] = True
    assert not spoof(b"ZZ_SPOOF_B")
    SETTINGS._values["source_lock"] = False
    sg = ok(c.post("/api/vehicle/signing", json={"enable": True, "confirm": True}))
    assert sg["active"] and sg["vehicle_signed"] and sg["key_stored"]
    assert not spoof(b"ZZ_SPOOF_C")
    assert ok(c.get("/api/vehicle/signing"))["rejected"] >= 1
    assert ok(press(c, "/api/flight/mode", {"mode": "ALT_HOLD"})) and main.FLIGHT.mode == "ALT_HOLD"      # commands work on the signed link
    sg = ok(c.post("/api/vehicle/signing", json={"enable": False, "confirm": True}))
    assert not sg["active"] and not sg["key_stored"]
    assert wait(lambda: not ok(c.get("/api/vehicle/signing"))["vehicle_signed"], 6)


def test_operator_screen_closed_triggers_gcs_failsafe(station):
    """The screen closes -> the heartbeat stops -> the vehicle returns by itself after FS_GCS_TIMEOUT."""
    c = station("copter")
    start(c, {})
    for name, val in (("FS_GCS_ENABLE", 1), ("MAV_GCS_SYSID" if "MAV_GCS_SYSID" in main.VEHICLE.params else "SYSID_MYGCS", 254), ("FS_GCS_TIMEOUT", 5)):
        ok(c.post("/api/vehicle/param", json={"name": name, "value": val, "confirm": True}))
    assert wait(lambda: press(c, "/api/flight/takeoff", {"alt": 10}).status_code == 200, 70), main.VEHICLE.statustext[-5:]
    assert wait(lambda: (ok(c.get("/api/flight"))["telemetry"].get("alt") or 0) > 8, 30)
    t0 = time.monotonic()
    assert wait(lambda: main.FLIGHT.mode in ("RTL", "LAND", "SMART_RTL"), 25, watched=False), "no failsafe: is the heartbeat still running?"
    assert 5 <= time.monotonic() - t0 <= 15


@pytest.mark.parametrize("name", AIRFRAMES)
def test_upload_reboot_and_hover(name, station):
    parts, prop, cells = AIRFRAMES[name]
    vehicle_kind = "plane" if "vtol_frame" in parts else "copter"
    c = station(vehicle_kind)
    build = {"components": {
        "flight_controller": [{"ports": "TELEM1=1, TELEM2=2, GPS1=4", "batt_volt_pin": 8, "batt_curr_pin": 4}], "esc": [ESC],
        "motor": [{"kv": 900, "poles": 14, "max_current_a": 25}], "propeller": [{"diameter_in": prop}],
        "battery": [{"cells": cells, "capacity_mah": 6000}], "power_module": [{"monitor": 4, "volt_mult": 18, "amp_per_volt": 36}],
        "gps": [{"interface": "uart", "port": "GPS1", "compass": True}], "telemetry": [{"port": "TELEM1", "protocol": 2, "baud": 57}], **parts}, "options": {}}
    start(c, build)
    for _round in range(3):                    # new parameters appear after enabling a group and a reboot
        todo = [p for p in ok(c.post("/api/generate", json=build))["params"] if p["status"] not in ("same", "kept")]
        if not todo:
            break
        job = ok(c.post("/api/vehicle/write", json={"params": [{k: p[k] for k in ("name", "value", "bits")} for p in todo]}))["id"]
        done = wait(lambda: (j := ok(c.get(f"/api/vehicle/jobs/{job}")))["state"] != "running" and j, 40)
        assert done["state"] == "done" and not [r for r in done["results"] if r["status"] == "failed"], done
        ok(c.post("/api/vehicle/reboot"))
        time.sleep(3)
        assert wait(lambda: main.VEHICLE.connected, 25), "no link after the reboot"
        assert wait(main._params_complete, 60), "the parameters were not read again after the reboot"
    assert not todo, "still different on the vehicle: " + str([p["name"] for p in todo])
    # both paths end in the same takeoff command of the application
    if vehicle_kind == "plane":
        assert wait(lambda: press(c, "/api/flight/mode", {"mode": "GUIDED"}).status_code == 200, 20)
    assert wait(lambda: press(c, "/api/flight/takeoff", {"alt": 10}).status_code == 200, 70), main.VEHICLE.statustext[-5:]
    seen = []

    def climbed():
        s = ok(c.get("/api/flight"))
        seen.append((s["mode"], s["armed"], s["telemetry"].get("alt"), s["telemetry"].get("throttle")))
        return s if (s["telemetry"].get("alt") or 0) > 8.5 else None
    state = wait(climbed, 30)
    assert state and state["armed"] and state["simulated"], (seen[::12], main.VEHICLE.statustext[-5:])
    time.sleep(4)
    t = ok(c.get("/api/flight"))["telemetry"]
    assert 8 < t["alt"] < 12 and abs(t["roll"]) < 10 and abs(t["pitch"]) < 12, t
    if vehicle_kind == "copter":               # a motor that turns the wrong way round shows only here
        ok(press(c, "/api/flight/goto", {"lat": t["lat"], "lon": t["lon"] + 0.0006, "alt": 10, "confirm": True}))          # 50 m to the east, it started facing north
        heading = lambda: ok(c.get("/api/flight"))["telemetry"]["heading"]       # noqa: E731
        assert wait(lambda: 70 < heading() < 110, 12), heading()
