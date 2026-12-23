"""Connection, parameters, bulk write with backup, reboot, signing, flight logs."""
import math
from types import SimpleNamespace

import pytest

from test_unit_api_support import (H, PARAMS, REPLAY, VEHICLE, args, clean, client, clock, connect, need_confirm, post, refusal, seen)  # noqa: F401

from platform_checks import assert_private

from app import logs, main, paramfile, vehicle
from app.adsb import TRAFFIC
from app.flight import FLIGHT
from app.logs import LOGS, LogJob
from app.settings import SETTINGS
from app.simulator import SIM, SimError
from app.vehicle import VehicleError, WriteJob, save_signing_keys, set_label

P = "/api/vehicle/"


def raw(c, path, text):
    return c.post(path, content=text, headers={**seen(), "Content-Type": "application/json"})


# ------------------------------------------------------------------ connecting
@pytest.fixture
def steps(monkeypatch):
    """What happens during a connection, in order."""
    log = []
    monkeypatch.setattr(SIM, "stop", lambda: log.append("simulator off"))
    monkeypatch.setattr(REPLAY, "stop", lambda: log.append("replay off"))
    monkeypatch.setattr(FLIGHT, "reset", lambda: log.append("old telemetry gone"))
    monkeypatch.setattr(TRAFFIC, "clear", lambda: log.append("traffic gone"))
    monkeypatch.setattr(VEHICLE, "connect", lambda url, baud, wanted=None, forget=None: (forget(), log.append((url, baud))) and VEHICLE.conn)
    monkeypatch.setattr(FLIGHT, "ensure_streams", lambda: log.append("streams"))
    monkeypatch.setattr(VEHICLE, "fetch_params", lambda: log.append("parameters"))
    yield log
    monkeypatch.undo()


@pytest.mark.parametrize("body,link", [({}, ("udpin:127.0.0.1:14551", 115200)), ({"url": "/dev/ttyACM0", "baud": 57600}, ("/dev/ttyACM0", 57600)),
                                       ({"url": "tcp:127.0.0.1:5762"}, ("tcp:127.0.0.1:5762", 115200))])
def test_connecting_leaves_nothing_of_the_previous_source(client, steps, body, link):
    r = post(client, P + "connect", body)
    assert r.status_code == 200 and {"connected", "armed", "simulator", "simulated"} <= set(r.json())
    i = steps.index(link)
    assert set(steps[:i]) == {"simulator off", "replay off", "old telemetry gone", "traffic gone"} and steps[i + 1:] == ["streams", "parameters"]


@pytest.mark.parametrize("error", [VehicleError("no autopilot heartbeat"), OSError(2, "could not open port"), PermissionError(13, "Permission denied")])
def test_failed_connection_is_reported(client, steps, monkeypatch, error):
    def fail(*_a, **_kw):
        raise error
    monkeypatch.setattr(VEHICLE, "connect", fail)
    r = post(client, P + "connect")
    assert r.status_code == 400 and str(error) in r.json()["detail"] and "parameters" not in steps


def test_incomplete_parameter_list_is_reported(client, steps, monkeypatch):
    def fail():
        raise VehicleError("incomplete (400/1200)")
    monkeypatch.setattr(VEHICLE, "fetch_params", fail)
    assert "400/1200" in post(client, P + "connect").json()["detail"]


BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 111100, 115200, 230400, 256000, 460800, 500000, 921600, 1500000, 2000000]


@pytest.mark.parametrize("baud", BAUDS)
def test_supported_speeds(client, steps, baud):
    assert post(client, P + "connect", {"url": "/dev/ttyUSB0", "baud": baud}).status_code == 200 and ("/dev/ttyUSB0", baud) in steps


@pytest.mark.parametrize("body", [{"baud": 0}, {"baud": -57600}, {"baud": 57601}, {"baud": "57600"}, {"baud": 57600.0}, {"baud": None}, {"baud": True},
                                  {"url": ""}, {"url": None}, {"url": 5}, {"url": "x" * 201}])
def test_invalid_connection_changes_nothing(client, steps, body):
    assert post(client, P + "connect", body).status_code == 422 and steps == []


@pytest.mark.parametrize("url", ["udpin:127.0.0.1:99999", "tcp:127.0.0.1:abc", "tcp:", "weird:thing"])
def test_invalid_address(client, clock, url):
    assert post(client, P + "connect", {"url": url}).status_code in (400, 422)


@pytest.mark.parametrize("url", ["udpin:192.168.1.5:14550", "udpin:10.0.0.1:14550", "mcast:239.255.145.50:14550", "tcpin:192.168.1.5:5760"])
def test_listening_on_the_network_needs_the_setting(client, clock, url):
    r = post(client, P + "connect", {"url": url})
    assert r.status_code == 400 and "Only this computer" in r.json()["detail"] and VEHICLE.conn is None


def test_disconnect(client, connect, monkeypatch):
    connect(armed=True)
    stopped = []
    monkeypatch.setattr(SIM, "stop", lambda: stopped.append(1))
    r = post(client, P + "disconnect").json()
    assert (r["link_open"], r["connected"], r["armed"], r["param_count"], r["params_received"], r["system_id"]) == (False, False, False, 0, 0, 0)
    assert VEHICLE.conn is None and stopped == [1]


def test_disconnect_ends_a_replay(client, monkeypatch):
    stopped = []
    monkeypatch.setattr(REPLAY, "stop", lambda: stopped.append(1))
    assert post(client, P + "disconnect").status_code == 200 and stopped


def test_status(client, connect):
    v = connect(armed=True)
    s = client.get("/api/vehicle", headers=H).json()
    assert (s["connected"], s["link_open"], s["armed"], s["system_id"], s["firmware"], s["autopilot"], s["metadata_version"]) == (
        True, True, True, 1, "4.6.3", "ArduCopter", "4.6")
    assert s["param_count"] == s["params_received"] == len(PARAMS) and s["params_loading"] is False and s["simulated"] is False
    v.clock.now += 5
    assert client.get("/api/vehicle", headers=H).json()["connected"] is False and v.sent == []


# ------------------------------------------------------------------ serial ports
def port(device, description="n/a", manufacturer=None, hwid="USB VID:PID=1:2", vid=1):
    return SimpleNamespace(device=device, description=description, manufacturer=manufacturer, hwid=hwid, vid=vid)


def test_serial_ports(client, monkeypatch):
    from serial.tools import list_ports
    monkeypatch.setattr(list_ports, "comports", lambda: [
        port("/dev/ttyS0", hwid="n/a", vid=None), port("/dev/ttyZ9", hwid=None, vid=None), port("/dev/ttyUSB5", "Some adapter"),
        port("/dev/ttyUSB0", "CP2102 USB to UART", "Silicon Labs CP210x"), port("/dev/ttyACM0", "CubeOrange", "ArduPilot"), port("/dev/ttyACM1")])
    r = client.get(P + "ports", headers=H).json()
    assert [(p["device"], p["hint"]) for p in r] == [("/dev/ttyACM0", "autopilot"), ("/dev/ttyUSB0", "telemetry"), ("/dev/ttyACM1", ""), ("/dev/ttyUSB5", "")]
    assert r[0]["description"] == "CubeOrange ArduPilot" and r[2]["description"] == "/dev/ttyACM1"


def test_no_serial_ports(client, monkeypatch):
    from serial.tools import list_ports
    monkeypatch.setattr(list_ports, "comports", lambda: [])
    assert client.get(P + "ports", headers=H).json() == []


def test_without_pyserial(client, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "serial.tools", None)
    assert client.get(P + "ports", headers=H).json() == []


# ------------------------------------------------------------------ reading parameters
@pytest.mark.parametrize("armed", [False, True])
def test_refresh_reads_everything_again(client, connect, armed):
    v = connect(armed=armed)
    v.params["WPNAV_SPEED"] = 777.0
    r = post(client, P + "refresh").json()
    assert r["param_count"] == r["params_received"] == len(PARAMS) and r["params_loading"] is False
    assert VEHICLE.params["WPNAV_SPEED"] == 777 and {m.get_type() for m in v.sent} == {"PARAM_REQUEST_LIST"}


def test_lost_parameters_are_requested_individually(client, connect):
    v = connect()
    v.silent.add("PARAM_REQUEST_LIST")
    names = list(v.params)
    v.on_message = lambda m: ([v._param(n) for n in names if n != "FRAME_CLASS"] if m.get_type() == "PARAM_REQUEST_LIST"
                              else v._param(names[m.param_index]) if m.get_type() == "PARAM_REQUEST_READ" else None)
    assert post(client, P + "refresh").status_code == 200
    assert [m.param_index for m in v.got("PARAM_REQUEST_READ")] == [names.index("FRAME_CLASS")] and VEHICLE.params == PARAMS


def test_refresh_without_an_answer(client, connect):
    v = connect()
    v.silent.add("PARAM_REQUEST_LIST")
    r = post(client, P + "refresh")
    assert r.status_code == 400 and "incomplete" in r.json()["detail"] and VEHICLE.params_loading is False


def test_parameter_list(client, connect):
    connect(params={**PARAMS, "NEW_THING": 1.5})
    r = {p["name"]: p for p in client.get(P + "params", headers=H).json()}
    assert "horizontally" in r["WPNAV_SPEED"].pop("d")
    assert list(r) == sorted(r) and r["WPNAV_SPEED"] == {"name": "WPNAV_SPEED", "value": 500, "h": "Waypoint Horizontal Speed Target", "u": "cm/s",
                                                        "r": [10, 2000], "v": None, "b": None, "rb": None}
    assert r["NEW_THING"] == {"name": "NEW_THING", "value": 1.5, "h": None, "u": None, "r": None, "v": None, "b": None, "rb": None, "d": None}


def test_parameter_list_without_a_vehicle(client):
    assert client.get(P + "params", headers=H).json() == []


def test_parameter_list_with_nan(client, connect):
    connect(params={**PARAMS, "COMPASS_OFS_X": math.nan})
    assert client.get(P + "params", headers=H).status_code == 200


# ------------------------------------------------------------------ writing one parameter
def write(c, name="WPNAV_SPEED", value=600, **kw):
    return post(c, P + "param", {"name": name, "value": value, **kw})


@pytest.mark.parametrize("name,value", [("WPNAV_SPEED", 600), ("wpnav_speed", 600), ("WPNAV_SPEED", 10), ("WPNAV_SPEED", 2000), ("BATT_CAPACITY", 12345),
                                        ("FRAME_CLASS", 2), ("SERVO1_FUNCTION", 34)])
def test_parameter_is_written_and_verified(client, connect, name, value):
    v = connect()
    r = write(client, name, value)
    assert r.json() == {"name": name.upper(), "value": value}
    assert [(m.get_type(), m.param_id, m.param_value, m.param_type, m.target_system) for m in v.sent] == [("PARAM_SET", name.upper(), value, 9, 1)]
    assert v.params[name.upper()] == value


def test_fraction_survives_single_precision(client, connect):
    connect(params={**PARAMS, "ATC_RAT_PIT_P": 0.135})
    assert write(client, "ATC_RAT_PIT_P", 0.1234567).json()["value"] == pytest.approx(0.1234567, rel=1e-6)


@pytest.mark.parametrize("name", ["RC1_MIN", "RC1_MAX", "RC1_TRIM"])
@pytest.mark.parametrize("value,ask", [(800, False), (1100, False), (2200, False), (799, True), (2201, True), (0, True)])
def test_radio_calibration_values(client, connect, name, value, ask):
    v = connect(params={**PARAMS, name: 1500.0})
    r = write(client, name, value)
    if ask:
        assert need_confirm(r) and "800..2200" in r.text and v.sent == []
        r = write(client, name, value, confirm=True)
    assert r.status_code == 200 and v.params[name] == value


@pytest.mark.parametrize("name", ["WPNAV_SPEED", "BATT_CAPACITY", "RC1_MIN", "FENCE_ALT_MAX"])
def test_writing_in_flight_asks(client, connect, name):
    v = connect(armed=True, params={**PARAMS, name: 1000.0})
    assert need_confirm(write(client, name, 1100)) and v.sent == []
    assert write(client, name, 1100, confirm=True).status_code == 200 and v.params[name] == 1100


@pytest.mark.parametrize("name", ["FRAME_CLASS", "FRAME_TYPE", "MOT_PWM_TYPE", "SERVO1_FUNCTION", "SERVO16_FUNCTION", "SERVO_DSHOT_RATE", "SERVO_BLH_MASK",
                                  "CAN_P1_DRIVER", "BRD_SAFETY_DEFLT", "SERIAL1_PROTOCOL", "INS_ACCOFFS_X", "INS_GYROFFS_X", "AHRS_ORIENTATION",
                                  "COMPASS_ORIENT", "SCR_ENABLE"])
@pytest.mark.parametrize("spelling", [str.upper, str.lower])
def test_dangerous_parameters_never_in_flight(client, connect, name, spelling):
    v = connect(armed=True, params={**PARAMS, name: 1.0})
    assert refusal(write(client, spelling(name), 2, confirm=True), 409) and v.sent == []


@pytest.mark.parametrize("name", ["", "1ABC", "_X", "A-B", "A B", "A" * 17, "WPNAV_SPEED;", "\u011e", "A\u0000", "WPNAV_SPEED\n"])
def test_invalid_parameter_name(client, connect, name):
    v = connect()
    assert write(client, name).status_code == 422 and v.sent == []


@pytest.mark.parametrize("body", [{}, {"name": "WPNAV_SPEED"}, {"name": "WPNAV_SPEED", "value": "600"}, {"name": "WPNAV_SPEED", "value": None},
                                  {"name": "WPNAV_SPEED", "value": True}, {"name": "WPNAV_SPEED", "value": 6, "confirm": "yes"}, {"name": 5, "value": 6}])
def test_parameter_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, P + "param", body).status_code == 422 and v.sent == []


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_parameter_not_finite(client, connect, value):
    v = connect()
    assert refusal(raw(client, P + "param", f'{{"name": "WPNAV_SPEED", "value": {value}, "confirm": true}}'), 422) and v.sent == []


@pytest.mark.parametrize("name", ["FORMAT_VERSION", "format_version"])
def test_the_parameter_that_erases_all_others_is_never_written(client, connect, name):
    v = connect(params={**PARAMS, "FORMAT_VERSION": 120.0})
    r = write(client, name, 119, confirm=True)
    assert refusal(r, 409) and "erases ALL" in r.text and not need_confirm(r)
    r = post(client, P + "write", {"params": [{"name": "FORMAT_VERSION", "value": 13.0}]})
    assert refusal(r, 409) and v.sent == []


def test_writing_goes_on_while_new_parameters_are_being_read(client, connect):
    """BATT2_MONITOR makes more of them visible: the rest of a file was refused with 'The parameter list is not complete yet'."""
    v = connect()
    VEHICLE.params_known, VEHICLE.param_count = True, len(VEHICLE.params) + 9
    assert client.get("/api/flight", headers=H).json()["params_complete"] is False
    assert write(client).status_code == 200
    VEHICLE.params_known, VEHICLE.param_count = False, len(VEHICLE.params) + 9
    n = len(v.sent)
    assert refusal(write(client), 409) and len(v.sent) == n


def test_parameters_come_with_bits_reboot_and_description(client, connect):
    connect(params={**PARAMS, "GPS1_GNSS_MODE": 65.0, "GPS1_TYPE": 1.0, "INS_GYRO_FILTER": 20.0})
    VEHICLE.fw_version = "4.7.1"
    got = {p["name"]: p for p in client.get(P + "params", headers=H).json()}
    assert got["GPS1_GNSS_MODE"]["b"]["6"] == "GLONASS" and "Bitmask" in got["GPS1_GNSS_MODE"]["d"]
    assert got["GPS1_TYPE"]["rb"] and not got["INS_GYRO_FILTER"]["rb"]


def test_unknown_parameter(client, connect):
    v = connect()
    assert refusal(write(client, "NOT_THERE", 1, confirm=True), 404) and v.sent == []


@pytest.mark.parametrize("change", ["loading", "one missing", "count unknown"])
def test_no_writing_before_the_list_is_complete(client, connect, change):
    v = connect()
    if change == "loading":
        VEHICLE.params_loading = True
    elif change == "one missing":
        VEHICLE.params.pop("BATT_CAPACITY")
    else:
        VEHICLE.param_count = 0
    assert refusal(write(client, confirm=True), 409) and v.sent == []


def test_vehicle_keeps_another_value(client, connect):
    v = connect()
    v.take_param = lambda name, value: 500.0
    r = write(client)
    assert r.status_code == 409 and "600" in r.json()["detail"] and "500" in r.json()["detail"] and len(v.sent) == 1


def test_vehicle_does_not_confirm_the_parameter(client, connect):
    v = connect()
    v.silent.add("PARAM_SET")
    r = write(client)
    assert r.status_code == 409 and "no confirmation" in r.json()["detail"] and 2 <= len(v.sent) <= 5


def test_parameter_that_does_not_fit(client, connect):
    connect()
    assert write(client, "BATT_CAPACITY", 1e39, confirm=True).status_code in (409, 422)


# ------------------------------------------------------------------ writing a whole build
def bulk(c, *params):
    return post(c, P + "write", {"params": [dict(zip(("name", "value", "bits"), p)) for p in params]})


def results(r):
    return {x["name"]: x["status"] for x in r.json()["results"]}


def test_bulk_write(client, connect):
    v = connect()
    r = bulk(client, ("WPNAV_SPEED", 600), ("BATT_CAPACITY", 5000), ("NOT_THERE", 1))
    j = r.json()
    assert r.status_code == 200 and j["state"] == "done" and j["error"] is None and j["total"] == j["done"] == 3
    assert results(r) == {"WPNAV_SPEED": "written", "BATT_CAPACITY": "same", "NOT_THERE": "not_on_vehicle"}
    assert [(m.param_id, m.param_value) for m in v.got("PARAM_SET")] == [("WPNAV_SPEED", 600)]
    assert j["results"][0]["old"] == 500 and j["results"][0]["new"] == 600
    assert client.get(f"{P}jobs/{j['id']}", headers=H).json() == j and client.get(P + "jobs", headers=H).json() == [j]


def test_backup_is_complete_before_the_first_write(client, connect, tmp_path):
    v = connect()
    seen_files = []

    def look(m):
        if m.get_type() == "PARAM_SET":
            seen_files.extend(p.read_text(encoding="utf-8") for p in (tmp_path / "backups").iterdir())
    v.on_message = look
    j = bulk(client, ("WPNAV_SPEED", 600)).json()
    assert len(seen_files) == 1 and paramfile.loads(seen_files[0]) == PARAMS          # the old values
    name = j["backup"]
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [name], "only the file name: the page makes a link of it, also on Windows"
    assert_private(tmp_path / "backups" / name)
    r = client.get(f"{P}backups/{name}", headers=H)
    assert r.status_code == 200 and r.text == seen_files[0] and name in r.headers["content-disposition"]


def test_no_backup_no_write(client, connect, monkeypatch):
    v = connect()

    def full():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(VEHICLE, "backup", full)
    j = bulk(client, ("WPNAV_SPEED", 600)).json()
    assert j["state"] == "failed" and "No space left" in j["error"] and v.got("PARAM_SET") == []


@pytest.mark.parametrize("name,value,reboot", [("WPNAV_SPEED", 600, False), ("FRAME_CLASS", 2, True), ("SERVO1_FUNCTION", 34, True), ("FRAME_CLASS", 1, False),
                                               ("BATT_CAPACITY", 1, False), ("NOT_THERE", 1, True)])
def test_reboot_needed(client, connect, name, value, reboot):
    """Only if a parameter marked 'reboot required' in the metadata really changed, or parameters appear only after a restart."""
    connect()
    assert bulk(client, (name, value)).json()["reboot_needed"] is reboot


@pytest.mark.parametrize("old,bits,new", [(0, 4, 4), (3, 4, 7), (7, 4, 7), (1, 0, 1)])
def test_bits_are_added_to_the_current_value(client, connect, old, bits, new):
    v = connect(params={**PARAMS, "FLTMODE_GCSBLOCK": float(old)})
    bulk(client, ("FLTMODE_GCSBLOCK", 99, bits))
    assert v.params["FLTMODE_GCSBLOCK"] == new and len(v.got("PARAM_SET")) == (old != new)


def test_switches_are_written_first_and_reveal_new_parameters(client, connect):
    v = connect(params={**PARAMS, "INS_HNTCH_ENABLE": 0.0})

    def reveal(m):
        if m.get_type() == "PARAM_SET" and m.param_id == "INS_HNTCH_ENABLE":
            v.params["INS_HNTCH_FREQ"] = 80.0
    v.on_message = reveal
    r = bulk(client, ("BATT_CAPACITY", 6000), ("INS_HNTCH_FREQ", 100), ("INS_HNTCH_ENABLE", 1))
    assert [m.param_id for m in v.got("PARAM_SET")] == ["INS_HNTCH_ENABLE", "BATT_CAPACITY", "INS_HNTCH_FREQ"]
    assert set(results(r).values()) == {"written"} and v.params["INS_HNTCH_FREQ"] == 100
    assert [x["name"] for x in r.json()["results"]] == ["BATT_CAPACITY", "INS_HNTCH_FREQ", "INS_HNTCH_ENABLE"]      # in the order of the request


def test_one_refused_value_does_not_hide(client, connect):
    v = connect()
    v.take_param = lambda name, value: 500.0 if name == "WPNAV_SPEED" else value
    r = bulk(client, ("WPNAV_SPEED", 600), ("BATT_CAPACITY", 6000))
    assert results(r) == {"WPNAV_SPEED": "failed", "BATT_CAPACITY": "written"} and "500" in r.json()["results"][0]["error"]


def test_writing_stops_when_the_vehicle_is_armed(client, connect):
    v = connect()

    def arm(m):
        if m.get_type() == "PARAM_SET":
            v.armed = True; v.beat()
    v.on_message = arm
    j = bulk(client, ("BATT_CAPACITY", 6000), ("WPNAV_SPEED", 600)).json()
    assert j["state"] == "failed" and "ARMED" in j["error"] and len(v.got("PARAM_SET")) == 1


@pytest.mark.parametrize("prepare,text", [(lambda v: setattr(VEHICLE, "params_loading", True), "Loading"), (lambda v: setattr(VEHICLE, "armed", True), "ARMED"),
                                          (lambda v: setattr(VEHICLE, "conn", None), "not connected")])
def test_bulk_write_refused(client, connect, prepare, text):
    v = connect()
    prepare(v)
    r = bulk(client, ("WPNAV_SPEED", 600))
    assert r.status_code == 409 and text in r.json()["detail"] and v.sent == [] and VEHICLE.jobs == {}


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_one_bad_value_stops_the_whole_write(client, connect, value):
    v = connect()
    r = raw(client, P + "write", f'{{"params": [{{"name": "BATT_CAPACITY", "value": 1}}, {{"name": "WPNAV_SPEED", "value": {value}}}]}}')
    assert r.status_code == 409 and v.sent == [] and VEHICLE.jobs == {}


@pytest.mark.parametrize("body", [{}, {"params": None}, {"params": {}}, {"params": [{"name": "A"}]}, {"params": [{"name": "A B", "value": 1}]},
                                  {"params": [{"name": "A" * 17, "value": 1}]}, {"params": [{"name": "A", "value": "1"}]},
                                  {"params": [{"name": "A", "value": 1, "bits": 1.5}]}, {"params": [{"name": "A", "value": 1, "bits": "4"}]}])
def test_bulk_write_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, P + "write", body).status_code == 422 and v.sent == [] and VEHICLE.jobs == {}


@pytest.mark.parametrize("path", ["jobs/nope", "logs/jobs/nope"])
def test_unknown_job(client, path):
    assert client.get(P + path, headers=H).status_code == 404


def test_jobs_are_listed(client):
    assert client.get(P + "jobs", headers=H).json() == []
    VEHICLE.jobs["a"] = WriteJob(id="a", total=3)
    assert client.get(P + "jobs", headers=H).json()[0]["state"] == "running"


@pytest.mark.parametrize("name", ["nothing.param", "..%2Fsecret", "%2Fetc%2Fpasswd", "..%5Csecret"])
def test_backups_stay_in_their_folder(client, tmp_path, name):
    (tmp_path / "backups").mkdir()
    (tmp_path / "secret").write_text("secret", encoding="utf-8")
    r = client.get(f"{P}backups/{name}", headers=H)
    assert r.status_code == 404 and "secret" != r.text


@pytest.mark.parametrize("name", ["%2e%2e", "%2e"])
def test_backup_name_is_a_folder(client, tmp_path, name):
    (tmp_path / "backups").mkdir()
    assert client.get(f"{P}backups/{name}", headers=H).status_code == 404


# ------------------------------------------------------------------ reboot
@pytest.mark.parametrize("answer,text", [(4, "refused"), (None, "may have received it or not")])
def test_a_reboot_that_does_not_happen_is_told(client, connect, answer, text):
    """The parameters were thrown away and "Rebooting" was shown, but the vehicle went on (ESC_CALIBRATION=3, or the command got lost)."""
    v = connect()
    v.results[246] = answer
    r = post(client, P + "reboot")
    assert r.status_code == 400 and text in r.text and VEHICLE.connected and VEHICLE.params


def test_reboot(client, connect):
    v = connect()
    assert post(client, P + "reboot").json() == {"ok": True}
    assert [(m.command, args(m)) for m in v.sent] == [(246, [1, 0, 0, 0, 0, 0, 0])]
    assert VEHICLE.connected is False and VEHICLE.params == {}            # old values must not be shown as current
    v.beat()
    assert VEHICLE.connected is True


def test_no_reboot_while_armed(client, connect):
    v = connect(armed=True)
    r = post(client, P + "reboot")
    assert r.status_code == 400 and "ARMED" in r.json()["detail"] and v.sent == [] and VEHICLE.params == PARAMS


# ------------------------------------------------------------------ message signing
HEX = "0123456789abcdef" * 4


@pytest.fixture
def signing(monkeypatch):
    calls = []
    monkeypatch.setattr(VEHICLE, "enable_signing", lambda key: calls.append(key))
    monkeypatch.setattr(VEHICLE, "disable_signing", lambda: calls.append("off"))
    return calls


def sign(c, **kw):
    return post(c, P + "signing", {"enable": True, "confirm": True, **kw})


def test_signing_needs_confirmation(client, connect, signing):
    v = connect()
    for enable in (True, False):
        assert need_confirm(post(client, P + "signing", {"enable": enable}))
    assert signing == [] and v.sent == []


def test_key_from_hex_and_passphrase(client, connect, signing):
    import hashlib
    connect()
    assert sign(client, source="hex", secret=HEX).status_code == 200
    assert sign(client, source="passphrase", secret="correct horse battery").status_code == 200
    assert signing == [bytes.fromhex(HEX), hashlib.sha256(b"correct horse battery").digest()]


def test_random_keys_differ(client, connect, signing):
    connect()
    sign(client); sign(client)
    assert len(signing[0]) == len(signing[1]) == 32 and signing[0] != signing[1]


@pytest.mark.parametrize("body", [{"source": "hex", "secret": ""}, {"source": "hex", "secret": HEX[:-1]}, {"source": "hex", "secret": HEX + "0"}, {"source": "hex", "secret": "g" * 64},
                                  {"source": "hex", "secret": "0" * 64}, {"source": "passphrase", "secret": "short"}, {"source": "passphrase", "secret": " " * 40},
                                  {"source": "file"}, {"secret": "x" * 201}, {"label": "x" * 41}, {"enable": 1}, {"enable": "false"}, {"confirm": 1}])
def test_invalid_signing_request(client, connect, signing, body):
    connect()
    r = sign(client, **body)
    assert r.status_code == 422 and signing == []


def test_signing_off(client, connect, signing):
    connect()
    assert sign(client, enable=False).status_code == 200 and signing == ["off"]


def test_signing_failure_is_reported_without_the_key(client, connect, monkeypatch):
    connect()

    def fail(key):
        raise VehicleError("the vehicle did not accept the key")
    monkeypatch.setattr(VEHICLE, "enable_signing", fail)
    r = sign(client, source="hex", secret=HEX, label="x")
    assert r.status_code == 409 and HEX not in r.text and vehicle.load_labels() == {}


def test_signing_refused_while_armed(client, connect):
    v = connect(armed=True)
    for enable in (True, False):
        r = sign(client, enable=enable)
        assert r.status_code == 409 and "ARMED" in r.text and v.sent == []


@pytest.mark.parametrize("label,stored", [("Survey drone", "Survey drone"), ("  a\tb  ", "ab"), ("   ", ""), ("", ""), ("Ke\u015fif", "Ke\u015fif")])
def test_signing_label(client, connect, signing, label, stored):
    connect()
    assert sign(client, label=label).json()["label"] == stored and vehicle.load_labels() == {"1": stored}


def test_signing_without_a_label_keeps_the_old_one(client, connect, signing):
    connect()
    set_label(1, "old")
    assert sign(client).status_code == 200 and vehicle.load_labels() == {"1": "old"}


def test_key_is_only_shown_on_request(client, connect):
    connect()
    save_signing_keys({"1": HEX, "2": "ff" * 32})
    assert HEX not in client.get(P + "signing", headers=H).text and HEX not in client.get("/api/flight", headers=H).text
    r = post(client, P + "signing/export")
    assert need_confirm(r) and HEX not in r.text
    r = post(client, P + "signing/export", {"confirm": True})
    assert r.json() == {"key": HEX} and r.headers["cache-control"] == "no-store"


def test_stored_key_is_deleted_only_after_a_question(client):
    save_signing_keys({"1": HEX, "2": "ff" * 32})
    listed = client.get(P + "signing/keys", headers=H)
    assert listed.json() == [{"system": 1, "label": ""}, {"system": 2, "label": ""}] and HEX not in listed.text
    r = post(client, P + "signing/forget", {"system": 1})
    assert need_confirm(r) and "ID 1" in r.text and "1" in vehicle.load_signing_keys()
    assert post(client, P + "signing/forget", {"system": 1, "confirm": True}).json() == [{"system": 2, "label": ""}]
    assert vehicle.load_signing_keys() == {"2": "ff" * 32}
    assert post(client, P + "signing/forget", {"system": 0, "confirm": True}).status_code == 422


@pytest.mark.parametrize("connected,keys", [(True, {}), (True, {"2": HEX}), (False, {"0": HEX, "1": HEX})])
def test_no_key_to_show(client, connect, connected, keys):
    if connected:
        connect()
    save_signing_keys(keys)
    r = post(client, P + "signing/export", {"confirm": True})
    assert r.status_code == 404 and HEX not in r.text


# ------------------------------------------------------------------ flight logs
def test_log_list(client, connect):
    v = connect()
    v.logs = [(1, 500), (3, 1000)]
    r = client.get(P + "logs", headers=H).json()
    assert [(x["id"], x["size"]) for x in r["result"]] == [(1, 500), (3, 1000)] and {m.get_type() for m in v.sent} == {"LOG_REQUEST_LIST", "LOG_REQUEST_END"}


def test_no_logs(client, connect):
    connect()
    assert client.get(P + "logs", headers=H).json()["result"] == []


def test_log_list_without_an_answer(client, connect):
    v = connect()
    v.silent.add("LOG_REQUEST_LIST")
    v.clock.now = VEHICLE.last_heartbeat - 100
    assert client.get(P + "logs", headers=H).status_code == 409


@pytest.mark.parametrize("call", [lambda c: c.get(P + "logs", headers=H), lambda c: post(c, P + "logs/download", {"id": 1}),
                                  lambda c: post(c, P + "logs/erase", {"confirm": True})])
def test_logs_only_on_the_ground(client, connect, call):
    v = connect(armed=True)
    LOGS.entries = {1: {"id": 1, "size": 10}}
    r = call(client)
    assert r.status_code == 409 and "ARMED" in r.json()["detail"] and v.sent == []


def test_erase(client, connect):
    v = connect()
    v.logs = [(1, 500)]
    assert need_confirm(post(client, P + "logs/erase")) and v.sent == [] and v.logs
    assert post(client, P + "logs/erase", {"confirm": True}).json() == {"ok": True, "result": 0}
    assert len(v.got("LOG_ERASE")) == 1 and v.logs == []


def test_erase_that_did_not_work_is_visible(client, connect):
    v = connect()
    v.logs = [(1, 500)]
    v.silent.add("LOG_ERASE")
    assert post(client, P + "logs/erase", {"confirm": True}).json()["result"] == 1


@pytest.fixture
def no_thread(monkeypatch):
    started = []
    monkeypatch.setattr(logs, "start_thread", lambda fn, *a: started.append(a))
    return started


def test_log_download(client, connect, no_thread):
    connect()
    LOGS.entries, LOGS._listed = {7: {"id": 7, "size": 900}}, (VEHICLE.conn, VEHICLE.target_system)
    j = post(client, P + "logs/download", {"id": 7}).json()
    assert (j["log_id"], j["total"], j["state"]) == (7, 900, "running") and len(no_thread) == 1
    assert client.get(f"{P}logs/jobs/{j['id']}", headers=H).json()["id"] == j["id"]
    r = post(client, P + "logs/download", {"id": 7})
    assert r.status_code == 409 and len(no_thread) == 1


@pytest.mark.parametrize("entries", [{}, {2: {"id": 2, "size": 5}}, {1: {"id": 1, "size": 2 * 1024 ** 3 + 1}}])
def test_log_that_cannot_be_downloaded(client, connect, no_thread, entries):
    connect()
    LOGS.entries, LOGS._listed = entries, (VEHICLE.conn, VEHICLE.target_system)
    assert post(client, P + "logs/download", {"id": 1}).status_code == 409 and no_thread == [] and LOGS.jobs == {}


@pytest.mark.parametrize("body", [{}, {"id": -1}, {"id": 65536}, {"id": "1"}, {"id": 1.0}, {"id": None}, {"id": True}])
def test_log_download_with_wrong_types(client, connect, no_thread, body):
    connect()
    assert post(client, P + "logs/download", body).status_code == 422 and no_thread == []


def test_cancel(client):
    assert not LOGS._cancel.is_set()
    assert post(client, P + "logs/cancel").json() == {"ok": True} and LOGS._cancel.is_set()


def test_log_job(client):
    LOGS.jobs["abc"] = LogJob(id="abc", log_id=1, total=10, done=5)
    assert client.get(P + "logs/jobs/abc", headers=H).json()["done"] == 5


NAME = "20260102-030405_log7.bin"


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    (tmp_path / "secret.bin").write_text("secret", encoding="utf-8")
    (d / NAME).write_bytes(b"\xa3\x95data")
    (d / "notes.txt").write_text("x", encoding="utf-8")
    return d


def test_log_files(client, folder):
    (folder / "20270102-030405_log8.bin").write_bytes(b"12345")
    r = client.get("/api/logs/files", headers=H).json()
    assert [(f["name"], f["size"]) for f in r] == [("20270102-030405_log8.bin", 5), (NAME, 6)]
    r = client.get(f"/api/logs/files/{NAME}", headers=H)
    assert r.content == b"\xa3\x95data" and r.headers["content-type"] == "application/octet-stream" and NAME in r.headers["content-disposition"]


def test_no_log_folder(client):
    assert client.get("/api/logs/files", headers=H).json() == []


@pytest.mark.parametrize("name", ["notes.txt", "..%2Fsecret.bin", "%2e%2e", "20260102-030405_log9.bin", NAME + ".bak", "x" + NAME, NAME.upper()])
@pytest.mark.parametrize("tail", ["", "/summary"])
def test_only_log_files_are_served(client, folder, name, tail):
    r = client.get(f"/api/logs/files/{name}{tail}", headers=H)
    assert r.status_code == 404 and "secret" not in r.text


def test_summary(client, folder, monkeypatch):
    monkeypatch.setattr(main, "summarize_log", lambda p: {"file": p.name})
    assert client.get(f"/api/logs/files/{NAME}/summary", headers=H).json() == {"file": NAME}


def test_summary_of_a_damaged_log(client, folder, monkeypatch):
    def broken(_p):
        raise ValueError("bad header")
    monkeypatch.setattr(main, "summarize_log", broken)
    r = client.get(f"/api/logs/files/{NAME}/summary", headers=H)
    assert r.status_code == 422 and "bad header" in r.json()["detail"]


# ------------------------------------------------------------------ simulator next to a vehicle
@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(SIM, "start", lambda *a: calls.append(a))
    return calls


def test_simulator_never_next_to_a_vehicle(client, connect, started):
    v = connect()
    v.clock.now += 100                        # also when the vehicle is silent at the moment: the link is open
    r = post(client, "/api/simulator/start")
    assert r.status_code == 409 and "disconnect" in r.json()["detail"] and started == []


@pytest.mark.parametrize("body,home,fresh", [({}, None, False), ({"lat": 40, "lon": 30}, (40, 30, 0), False), ({"lat": -90, "lon": -180, "alt": 6000}, (-90, -180, 6000), False),
                                             ({"lat": 0, "lon": 0, "alt": -500, "fresh": True}, (0, 0, -500), True), ({"lat": 40}, None, False), ({"lon": 30}, None, False)])
def test_simulator_start(client, started, body, home, fresh):
    assert post(client, "/api/simulator/start", {**body, "components": {"a": []}, "options": {"b": 1}}).status_code == 200
    components, options, firmware, link, at, new = started[0]
    assert (components, options, firmware, at, new) == ({"a": []}, {"b": 1}, None, home, fresh) and link is main._open_simulator


def test_simulator_again_after_it_has_ended(client, connect, started, monkeypatch):
    """The link of a simulator that crashed is still open; it must not keep the operator from starting a new one."""
    connect()
    monkeypatch.setattr(SIM, "url", VEHICLE.url)
    assert post(client, "/api/simulator/start").status_code == 200 and len(started) == 1 and VEHICLE.conn is None


def test_late_simulator_does_not_close_the_link_of_a_vehicle(client, connect, monkeypatch):
    """The simulator was stopped while it started; its link request comes after the vehicle was connected."""
    v = connect()
    conn = VEHICLE.conn
    monkeypatch.setattr(SIM, "url", "")
    with pytest.raises(VehicleError):
        main._open_simulator("udpin:127.0.0.1:40000")
    assert VEHICLE.conn is conn and VEHICLE.connected and v.sent == []


def test_simulator_that_cannot_start(client, monkeypatch):
    def fail(*_a):
        raise SimError("already running")
    monkeypatch.setattr(SIM, "start", fail)
    r = post(client, "/api/simulator/start")
    assert r.status_code == 409 and r.json()["detail"] == "already running"


@pytest.mark.parametrize("body", [{"lat": "40"}, {"lat": 90.1}, {"lon": -180.1}, {"alt": 6001}, {"alt": -501}, {"fresh": 1}, {"components": []}])
def test_simulator_with_wrong_values(client, started, body):
    assert post(client, "/api/simulator/start", body).status_code == 422 and started == []


@pytest.mark.parametrize("own,busy,cut", [(True, False, True), (False, True, True), (False, False, False)])
def test_stopping_the_simulator_only_closes_its_own_link(client, connect, monkeypatch, own, busy, cut):
    """Also when the program has crashed (SIM.running is False here): its dead link would block the next start."""
    connect()
    stopped = []
    monkeypatch.setattr(SIM, "url", VEHICLE.url if own else "udpin:127.0.0.1:40000")
    monkeypatch.setattr(type(SIM), "busy", property(lambda self: busy))
    monkeypatch.setattr(SIM, "stop", lambda: stopped.append(1))
    assert post(client, "/api/simulator/stop").status_code == 200 and stopped
    assert (VEHICLE.conn is None) is cut


def test_simulator_status(client, monkeypatch):
    monkeypatch.setattr(main, "find_program", lambda kind: "x" if kind == "plane" else None)
    r = client.get("/api/simulator", headers=H).json()
    assert r["installed"] == {"copter": False, "plane": True} and r["phase"] == "off" and r["running"] is False


@pytest.mark.parametrize("name,value,why,want", [("BATT_VOLT_PIN", 8, True, None), ("BATT_MONITOR", 21, True, 4), ("WPNAV_SPEED", 600, False, 600)])
def test_simulated_hardware_is_left_out_of_a_write(client, connect, monkeypatch, name, value, why, want):
    v = connect(params={**PARAMS, name: 0.0})
    monkeypatch.setattr(SIM, "linked", lambda url: True)
    monkeypatch.setattr(SIM, "plan", SimpleNamespace(keep_outputs=False))
    j = post(client, P + "write", {"params": [{"name": name, "value": value, "bits": 8 if why else None}]}).json()
    assert [m.param_value for m in v.got("PARAM_SET")] == ([] if want is None else [want])
    assert [(k["name"], k["wanted"], k["value"]) for k in j["kept"]] == ([(name, value, want)] if why else []) and all(k["reason"] for k in j["kept"])


def test_recording_state_is_visible(client, connect):
    connect()
    SETTINGS.force(record_telemetry=False)
    assert client.get("/api/flight", headers=H).json()["recording"]["on"] is False
