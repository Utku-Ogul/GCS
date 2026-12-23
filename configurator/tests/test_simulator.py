"""In-app ArduPilot simulator: airframe from the build, download, adaptation of hardware parameters, separation from real vehicles.
Nothing here needs the simulator itself; flights are in tests/test_simulator_sitl.py (GCS_SITL=1)."""
import io
import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, simulator as sim
from app.simulator import SimError, Simulator, adapt, make_plan

HEAD = {"X-GCS-Request": "1", "X-GCS-Client": "a" * 32}


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("GCS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GCS_SITL_DIR", raising=False)
    monkeypatch.setattr(sim, "REPO", tmp_path / "norepo")

    def offline(*_a):
        raise AssertionError("no test may use the network")
    monkeypatch.setattr(sim.urllib.request, "build_opener", offline)
    yield
    sim.SIM.stop()


def build(**over):
    parts = {"frame": [{"frame_class": 1, "frame_type": 1, "auw_g": 1800, "wheelbase_mm": 450}],
             "flight_controller": [{"ports": "TELEM1=1, TELEM2=2, GPS1=4", "batt_volt_pin": 8, "batt_curr_pin": 4}],
             "motor": [{"kv": 900, "max_current_a": 25}], "propeller": [{"diameter_in": 10}], "esc": [{"protocol": "pwm"}],
             "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}], "power_module": [{"monitor": 4, "volt_mult": 18, "amp_per_volt": 36}],
             "gps": [{"interface": "uart", "port": "GPS1", "compass": True}]}
    parts.update(over)
    return parts


# ---------------------------------------------------------------- airframe
def test_physics_comes_from_the_parts():
    plan, _r = make_plan(build())
    p = plan.physics
    assert plan.vehicle == "copter" and plan.model == "x"
    assert p["mass"] == 1.8 and p["diagonal_size"] == 0.45 and p["maxVoltage"] == 16.8 and p["battCapacityAh"] == 5
    assert p["disc_area"] == pytest.approx(4 * 3.14159 * 0.127 ** 2, rel=0.01)
    assert 0.1 < p["hoverThrOut"] < 0.8 and 5 < p["refCurrent"] < 60


def test_heavier_vehicle_hovers_with_more_throttle():
    light, heavy = (make_plan(build(frame=[{"frame_class": 1, "frame_type": 1, "auw_g": w}]))[0].physics for w in (1500, 3000))
    assert heavy["hoverThrOut"] > light["hoverThrOut"] and heavy["refCurrent"] > light["refCurrent"]


@pytest.mark.parametrize("cls,typ,model", [(1, 0, "+"), (1, 1, "x"), (1, 12, "bfx"), (2, 1, "hexax"), (4, 1, "octa-quad"), (5, 10, "y6"), (7, 1, "tri"), (12, 1, "dodeca-hexa")])
def test_model_per_frame(cls, typ, model):
    assert make_plan(build(frame=[{"frame_class": cls, "frame_type": typ}]))[0].model == model


def test_h_frame_reverses_the_yaw_of_x():
    p = make_plan(build(frame=[{"frame_class": 1, "frame_type": 3}]))[0].physics
    assert [p[f"motor{i}_yaw"] for i in range(1, 5)] == [-1, -1, 1, 1]


def test_custom_frame_positions():
    motors = [{"angle": 0, "dist": 1, "dir": "ccw"}, {"angle": 90, "dist": 2, "dir": "cw"}, {"angle": 180, "dist": 1, "dir": "ccw"}, {"angle": 270, "dist": 2, "dir": "cw"}]
    p = make_plan(build(frame=[{"frame_class": 15, "motors": motors, "auw_g": 1800, "wheelbase_mm": 400}]))[0].physics
    assert p["motor1_position"] == [0.2, 0, 0] and p["motor2_position"] == [0, 0.4, 0] and p["motor2_yaw"] == -1


def test_gps_is_on_the_port_of_the_build():
    plan, _r = make_plan(build())
    assert plan.gps == {4: 1} and plan.defaults["SERIAL4_PROTOCOL"] == 5
    args = sim.command_line(Path("p"), plan, 1234, 5678, sim.HOME)
    assert args[args.index("--serial4") + 1] == "GPS1" and args[args.index("--serial3") + 1] == "none:unused"


def test_without_gps_none_is_simulated():
    assert make_plan(build(gps=[]))[0].gps == {}


def test_broken_or_missing_build_flies_a_standard_quad():
    for comps in ({}, build(propeller=[])):
        plan, result = make_plan(comps)
        assert result is None and plan.model == "x" and plan.defaults["FRAME_CLASS"] == 1
    assert "Required part missing: Propeller" in plan.notes


def test_airframe_without_a_model_is_refused_not_replaced():
    with pytest.raises(SimError):
        make_plan(build(vtol_frame=[{"transition": "tilt_all"}]))


def test_a_tailsitter_says_that_the_model_does_not_take_off():
    plan, _r = make_plan(build(vtol_frame=[{"lift_layout": "quad_x", "transition": "tailsitter", "surfaces": "elevon"}]))
    assert plan.model.startswith("quadplane-copter_tailsitter") and any("does not take off" in n for n in plan.notes)
    plan, _r = make_plan(build(vtol_frame=[{"lift_layout": "quad_x"}]))
    assert not any("does not take off" in n for n in plan.notes)


def test_quadplane_outputs():
    plan, _r = make_plan(build(vtol_frame=[{"lift_layout": "quad_x"}]))
    assert plan.vehicle == "plane" and plan.model == "quadplane" and not plan.keep_outputs
    plan, _r = make_plan(build(vtol_frame=[{"lift_outputs": "9,10,11,12"}]))
    assert plan.keep_outputs and plan.defaults["SERVO5_FUNCTION"] == 33 and plan.notes


# ---------------------------------------------------------------- the program is started safely
def test_command_line_is_local_and_has_no_listening_ports():
    args = sim.command_line(Path("p"), make_plan({})[0], 1234, 5678, (1.5, -2.25, 30))
    assert args[args.index("--serial0") + 1] == "udpclient:127.0.0.1:1234" and "1.5000000,-2.2500000,30.0,0" in args
    assert not [a for a in args if a.startswith(("tcp", "mcast", "udpclient:0"))]
    assert args[args.index("--sysid") + 1] == "201"


def test_relative_file_names():
    """'C:\\...' would be cut at the ':' that separates model and file."""
    args = sim.command_line(Path("C:/x/ArduCopter.exe"), make_plan(build())[0], 1, 2, sim.HOME)
    assert args[args.index("--model") + 1] == "x:airframe.json" and args[args.index("--defaults") + 1] == "defaults.parm"


# ---------------------------------------------------------------- hardware parameters
@pytest.mark.parametrize("name,value", [("ATC_RAT_PIT_P", 0.1), ("FENCE_ENABLE", 1), ("MOT_PWM_TYPE", 6), ("BATT_LOW_VOLT", 14), ("BATT_CAPACITY", 5000),
                                        ("SERVO1_FUNCTION", 33), ("SERIAL1_PROTOCOL", 2), ("GPS1_TYPE", 1), ("BATT_MONITOR", 4), ("FS_THR_ENABLE", 1), ("Q_A_RAT_PIT_P", .2)])
def test_ordinary_parameters_are_written_as_on_a_real_vehicle(name, value):
    assert adapt(name, value) == (value, None)


@pytest.mark.parametrize("name,value,want", [("BATT_VOLT_PIN", 8, None), ("BATT_AMP_PERVLT", 36, None), ("SERIAL0_PROTOCOL", 2, None), ("CAN_P1_DRIVER", 1, None),
                                             ("AHRS_ORIENTATION", 8, None), ("BATT_MONITOR", 8, 4), ("GPS1_TYPE", 9, 1), ("GPS_TYPE", 17, 1), ("RNGFND1_TYPE", 27, 100), ("FLOW_TYPE", 6, 10)])
def test_hardware_parameters_are_replaced_with_a_reason(name, value, want):
    got, why = adapt(name, value)
    assert got == want and why


def test_outputs_are_kept_only_when_the_airframe_differs():
    assert adapt("SERVO9_FUNCTION", 33, keep_outputs=True)[0] is None and adapt("SERVO9_FUNCTION", 33)[1] is None


# ---------------------------------------------------------------- download
class Reply(io.BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


class Opener:
    def __init__(self, reply):
        self.reply, self.urls = reply, []

    def open(self, request, timeout):
        self.urls.append(request.full_url)
        return self.reply(request.full_url)


def magic(url):
    return (b"\x7fELF" if "linux" in url else b"MZ") + b"x" * 1000


@pytest.mark.parametrize("vehicle,windows,machine,files", [("copter", False, "x86_64", 1), ("plane", False, "x86_64", 1), ("copter", True, "AMD64", 11), ("plane", True, "AMD64", 11)])
def test_addresses(vehicle, windows, machine, files):
    got = sim.downloads(vehicle, windows, machine)
    assert len(got) == files and all(u.startswith("https://firmware.ardupilot.org/") for u, _n in got)
    assert got[0][1] == sim.program_name(vehicle, windows)


def test_unknown_computer():
    with pytest.raises(SimError):
        sim.downloads("copter", False, "riscv64")


@pytest.mark.parametrize("windows", [False, True])
def test_download_is_complete_and_checked(windows, monkeypatch):
    monkeypatch.setattr(sim, "downloads", lambda v, f=sim.downloads: f(v, windows, "x86_64"))
    monkeypatch.setattr(sim, "program_name", lambda v, w=None, f=sim.program_name: f(v, windows))
    opener = Opener(lambda u: Reply(magic(u)))
    program = sim.download("copter", opener=opener)
    assert program.is_file() and sim.find_program("copter") == program
    program.write_bytes(b"\x7fELF changed")                    # changed after the download: not started any more
    assert sim.find_program("copter") is None


@pytest.mark.parametrize("reply", [lambda u: Reply(b"<html>error page</html>"), lambda u: Reply(magic(u), length=5000), lambda u: Reply(b"")])
def test_bad_download_leaves_nothing_usable(reply, monkeypatch):
    monkeypatch.setattr(sim, "downloads", lambda v, f=sim.downloads: f(v, False, "x86_64"))
    with pytest.raises(SimError):
        sim.download("copter", opener=Opener(reply))
    assert sim.find_program("copter") is None and not list(sim.data_dir().rglob("*.part"))


def test_redirect_to_another_host_is_refused():
    with pytest.raises(SimError):
        sim._SameHost().redirect_request(None, None, 302, "", {}, "https://example.com/arducopter")


def test_too_large_download(monkeypatch):
    monkeypatch.setattr(sim, "MAX_FILE", 100)
    monkeypatch.setattr(sim, "downloads", lambda v, f=sim.downloads: f(v, False, "x86_64"))
    with pytest.raises(SimError):
        sim.download("copter", opener=Opener(lambda u: Reply(magic(u))))


# ---------------------------------------------------------------- process: a small Python program plays the simulator
@pytest.fixture
def fake_program(monkeypatch):
    real = sim.command_line
    code = "import time; print('ready', flush=True); time.sleep(60)"
    monkeypatch.setattr(sim, "command_line", lambda *a: [sys.executable, "-c", code, *real(*a)[1:]])
    monkeypatch.setattr(sim, "find_program", lambda v: Path(sys.executable))


def finish(s, *phases):
    import time
    for _i in range(100):
        if s.phase in phases:
            return s.status()
        time.sleep(0.05)
    raise AssertionError(s.status())


def test_start_and_stop(fake_program):
    s, urls = Simulator(), []
    s.start(build(), {}, None, urls.append)
    assert finish(s, "running")["running"] and urls == [s.url] and re.fullmatch(r"udpin:127\.0\.0\.1:\d+", s.url)
    proc = s.proc
    assert s.linked(s.url) and not s.linked("udpin:127.0.0.1:1") and not s.linked(None)
    with pytest.raises(SimError):
        s.start({}, {}, None, urls.append)
    s.stop()
    assert proc.poll() is not None and not s.running and s.status()["phase"] == "off" and not s.linked("")


def test_failed_connection_stops_the_program(fake_program):
    def refuse(_url):
        raise main.VehicleError("no heartbeat")
    s = Simulator()
    s.start({}, {}, None, refuse)
    assert "no heartbeat" in finish(s, "failed")["error"] and not s.running


def test_program_that_dies_is_reported(monkeypatch, fake_program):
    monkeypatch.setattr(sim, "command_line", lambda *a: [sys.executable, "-c", "print('PANIC: bad model')"])
    s = Simulator()

    def connect(_url):
        s.proc.wait(10)
    s.start({}, {}, None, connect)
    finish(s, "running", "failed")
    assert s.status()["phase"] == "failed" and "PANIC" in s.status()["error"]


def test_files_of_the_vehicle(fake_program):
    s = Simulator()
    s.start(build(), {}, None, lambda u: None)
    finish(s, "running")
    assert json.loads((s.folder / "airframe.json").read_text(encoding="utf-8"))["mass"] == 1.8
    text = (s.folder / "defaults.parm").read_text(encoding="utf-8")
    assert "FRAME_CLASS 1\n" in text and "SERIAL4_PROTOCOL 5\n" in text and "BATT_VOLT_PIN" not in text
    s.stop()


def test_parameters_survive_unless_reset(fake_program):
    s = Simulator()
    for fresh, there in ((False, True), (True, False)):
        s.start({}, {}, None, lambda u: None)
        finish(s, "running")
        s.stop()
        (s.folder / "eeprom.bin").write_bytes(b"x")
        s.start({}, {}, None, lambda u: None, fresh=fresh)
        finish(s, "running")
        assert (s.folder / "eeprom.bin").exists() is there
        s.stop()


# ---------------------------------------------------------------- server
@pytest.fixture
def client():
    return TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), headers=HEAD)


def test_refused_while_a_vehicle_is_connected(client, monkeypatch):
    monkeypatch.setattr(main.VEHICLE, "conn", object())
    r = client.post("/api/simulator/start", json={})
    assert r.status_code == 409 and main.SIM.phase == "off"


def test_needs_the_operator(client, monkeypatch):
    client.post("/api/simulator/stop")
    other = TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5001), headers={**HEAD, "X-GCS-Client": "b" * 32})
    assert other.post("/api/simulator/start", json={}).status_code == 423


@pytest.mark.parametrize("body", [{"lat": 91, "lon": 0}, {"lat": 0, "lon": 200}, {"alt": 99999}])
def test_bad_requests(client, body):
    assert client.post("/api/simulator/start", json=body).status_code == 422


def _written(client, monkeypatch, simulated):
    calls = []

    class Job:
        def as_dict(self):
            return {}
    monkeypatch.setattr(main.VEHICLE, "start_write", lambda wanted, kept: calls.append((wanted, kept)) or Job())
    monkeypatch.setattr(main.VEHICLE, "params_loading", False)
    monkeypatch.setattr(main.SIM, "linked", lambda url: simulated)
    monkeypatch.setattr(main.SIM, "plan", make_plan({})[0])
    params = [{"name": "FENCE_ENABLE", "value": 1}, {"name": "BATT_VOLT_PIN", "value": 8}, {"name": "GPS1_TYPE", "value": 9}]
    assert client.post("/api/vehicle/write", json={"params": params}).status_code == 200
    return {p["name"]: p["value"] for p in calls[0][0]}, [k["name"] for k in calls[0][1]]


def test_real_vehicle_gets_everything_unchanged(client, monkeypatch):
    assert _written(client, monkeypatch, False) == ({"FENCE_ENABLE": 1, "BATT_VOLT_PIN": 8, "GPS1_TYPE": 9}, [])


def test_simulator_gets_adapted_hardware_parameters(client, monkeypatch):
    assert _written(client, monkeypatch, True) == ({"FENCE_ENABLE": 1, "GPS1_TYPE": 1}, ["BATT_VOLT_PIN", "GPS1_TYPE"])


def test_build_for_the_other_firmware_cannot_be_written(client, monkeypatch):
    monkeypatch.setattr(type(main.VEHICLE), "connected", property(lambda self: True))
    monkeypatch.setattr(main.VEHICLE, "params", {"X": 1.0})
    monkeypatch.setattr(main.VEHICLE, "vehicle_type", 1)
    r = client.post("/api/generate", json={"components": build()}).json()
    assert r["vehicle"] is False and any("ArduPlane" in a["msg"] for a in r["alerts"])


# ---------------------------------------------------------------- Windows specifics, checked on every system
def test_windows_stops_the_whole_process_tree(monkeypatch):
    """After a reboot of the vehicle the Cygwin program lives on in a child process: ending only the first one would leave it flying."""
    calls = []
    s = Simulator()
    s.proc = type("P", (), {"pid": 4321, "poll": lambda self: None, "wait": lambda self, t: 0, "terminate": lambda self: calls.append("terminate")})()
    monkeypatch.setattr(sim, "WINDOWS", True)
    monkeypatch.setattr(sim.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(sim.subprocess, "run", lambda args, **kw: calls.append((args, kw["creationflags"])))
    s._kill()
    assert calls == [(["taskkill", "/PID", "4321", "/T", "/F"], 0x08000000)]


def test_windows_starts_without_a_console_window(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(sim, "WINDOWS", True)
    monkeypatch.setattr(sim.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(sim.subprocess, "Popen", lambda args, **kw: seen.update(args=args, **kw) or type("P", (), {"_handle": 77})())
    monkeypatch.setattr(sim.platform_files, "end_with_us", lambda handle: seen.update(job=handle))
    Simulator()._launch(tmp_path / "ArduCopter.exe", make_plan(build())[0], [], sim.HOME, False)
    assert seen["creationflags"] == 0x08000000 and seen["job"] == 77 and "start_new_session" not in seen
    assert not [a for a in seen["args"][1:] if "\\" in a or re.match(r"^[A-Za-z]:[\\/]", a)]        # relative names only


def test_simulator_files_are_in_the_folder_of_the_user(monkeypatch):
    monkeypatch.delenv("GCS_DATA_DIR")
    assert sim.REPO not in sim.data_dir().parents and Path(main.__file__).parent.parent not in sim.data_dir().parents
