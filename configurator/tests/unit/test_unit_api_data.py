"""Builds, generated parameters and export, settings, operator and observers, playback control, reference data."""
import errno
import json
import os
import struct
from types import SimpleNamespace

import pytest

from test_unit_api_support import (A, B, H, M, PARAMS, REPLAY, VEHICLE, clean, client, clock, connect, need_confirm, post, refusal, seen)  # noqa: F401

from platform_checks import assert_private

from app import main, paramfile, telemetry, versions
from app.adsb import TRAFFIC
from app.telemetry import RECORDER
from app.flight import FLIGHT
from app.observers import DOOR
from app.operators import OPERATORS, public_id
from app.safety import SafetyError
from app.settings import DEFAULTS, SETTINGS
from app.simulator import SIM, SimError


# ------------------------------------------------------------------ reference data
def test_catalog(client):
    r = client.get("/api/catalog").json()
    assert {"4.5", "4.6", "4.7"} <= set(r["versions"]) and r["default_version"] in r["versions"]
    ids = [c["id"] for c in r["categories"]]
    assert len(ids) == len(set(ids)) and {"frame", "battery", "motor", "gps"} <= set(ids)


@pytest.mark.parametrize("version,name,absent", [("4.6", "WPNAV_SPEED", "WP_SPD"), ("4.7", "WP_SPD", "WPNAV_SPEED"), ("4.6.3", "WPNAV_SPEED", "WP_SPD"),
                                                 ("99.0", "WP_SPD", "WPNAV_SPEED"), ("1.0", "WPNAV_SPEED", "WP_SPD")])
def test_parameter_names(client, version, name, absent):
    r = dict(client.get(f"/api/param-names/{version}").json())
    assert r[name] and absent not in r and list(r) == sorted(r)


@pytest.mark.parametrize("version", ["latest", "4", "%2e%2e", "x" * 3000, "-4.6", "copter-4.6"])
def test_parameter_names_of_a_wrong_version(client, version):
    r = client.get(f"/api/param-names/{version}")
    assert r.status_code == 422 and len(r.text) < 300


def test_version(client):
    r = client.get("/api/version").json()
    assert r["version"] == main.VERSION and r["version"] in r["build"]


# ------------------------------------------------------------------ saved builds
BUILD = {"firmware": "4.6", "name": "x", "components": {"motor": [{"kv": 900}], "gps": None, "frame": {"frame_class": 1}}, "options": {"a": 1}}


def save(c, name, body=None):
    return c.put(f"/api/builds/{name}", json=BUILD if body is None else body, headers=H)


def names(c):
    return client_get(c, "/api/builds").json()


def client_get(c, path):
    return c.get(path, headers=H)


@pytest.mark.parametrize("err", [errno.ENOSPC, errno.EROFS, errno.EACCES])
def test_a_disk_that_cannot_be_written_is_named(client, monkeypatch, err):
    def full(*a, **k):
        raise OSError(err, os.strerror(err), "/srv/someone/secret/path")
    monkeypatch.setattr(main.platform_files, "write_private", full)
    r = save(client, "Quad")
    assert r.status_code == 500 and os.strerror(err) in r.json()["detail"] and "someone" not in r.text and "x-content-type-options" in r.headers


@pytest.mark.parametrize("name", ["Quad", "My quad 5in", "Ke\u015fif \u0130HA", "a.b-c_d", "无人机", "x" * 80, "50%25", "X500/01", "a%2Fb"])
def test_save_load_delete(client, name, tmp_path):
    assert names(client) == []
    assert save(client, name).json() == {"ok": True}
    shown = name.replace("%25", "%").replace("%2F", "/")
    assert names(client) == [shown]
    assert client_get(client, f"/api/builds/{name}").json() == {**BUILD, "name": shown}        # the name of the address counts, not the body
    files = list((tmp_path / "builds").iterdir())
    assert len(files) == 1
    assert_private(files[0])
    assert client.delete(f"/api/builds/{name}", headers=H).json() == {"ok": True}
    assert names(client) == [] and client_get(client, f"/api/builds/{name}").status_code == 404


def test_saving_again_replaces(client):
    save(client, "Quad"); save(client, "Quad", {"options": {"b": 2}})
    assert names(client) == ["Quad"] and client_get(client, "/api/builds/Quad").json()["options"] == {"b": 2}


def test_list_is_sorted(client):
    for n in ("c", "a", "b"):
        save(client, n)
    assert names(client) == ["a", "b", "c"]


@pytest.mark.parametrize("name", ["..", "../x", "../../main", "..\\x", "/etc/passwd", ".", "a/../../b", ".hidden", "~", "$HOME", "a\x00b", "x\ny"])
def test_builds_stay_in_their_folder(client, tmp_path, name):
    from urllib.parse import quote
    save(client, quote(name, safe="").replace(".", "%2e"))
    everything = [p for p in tmp_path.rglob("*.json") if "cfg" not in p.parts]
    assert all(p.parent == tmp_path / "builds" for p in everything)


@pytest.mark.parametrize("name", ["_", "___", "%20", "!!!", "%F0%9F%9A%81"])
def test_name_without_usable_characters(client, name):
    for method in ("GET", "PUT", "DELETE"):
        r = client.request(method, f"/api/builds/{name}", json={} if method == "PUT" else None, headers=H)
        assert r.status_code == 400 and r.json()["detail"] == "Invalid build name"
    assert names(client) == []


@pytest.mark.parametrize("body", [{"firmware": "4"}, {"firmware": "4.6; rm"}, {"firmware": 4.6}, {"firmware": "latest"}, {"name": "x" * 81}, {"name": 5}, {"components": []},
                                  {"components": {"motor": "x"}}, {"components": {"motor": [1]}}, {"options": []}, []])
@pytest.mark.parametrize("method,path", [("PUT", "/api/builds/q"), ("POST", "/api/generate"), ("POST", "/api/export")])
def test_invalid_build(client, body, method, path):
    assert client.request(method, path, json=body, headers=H).status_code == 422 and names(client) == []


@pytest.mark.parametrize("content", ["", "{", "[]", "5", '{"name": null}', '{"name": 5}', "\xff"])
def test_damaged_build_does_not_hide_the_others(client, tmp_path, content):
    save(client, "Good")
    (tmp_path / "builds" / "bad.json").write_bytes(content.encode("latin-1"))
    r = client_get(client, "/api/builds")
    assert r.status_code == 200 and "Good" in r.json()


@pytest.mark.parametrize("content", [b"", b"{", b"\xff"])
def test_opening_a_damaged_build(client, tmp_path, content):
    save(client, "Good")
    (tmp_path / "builds" / "bad.json").write_bytes(content)
    assert client_get(client, "/api/builds/bad").status_code in (404, 409, 422)


def test_damaged_build_can_be_replaced_and_deleted(client, tmp_path):
    save(client, "Good")
    (tmp_path / "builds" / "bad.json").write_text("{", encoding="utf-8")
    assert save(client, "bad").status_code == 200 and client_get(client, "/api/builds/bad").json()["options"] == {"a": 1}
    (tmp_path / "builds" / "bad.json").write_text("{", encoding="utf-8")
    assert client.delete("/api/builds/bad", headers=H).status_code == 200 and names(client) == ["Good"]


@pytest.mark.parametrize("other", ["Quad_5", "Quad+5", "Quad 5!"])
def test_similar_names_are_different_builds(client, other):
    save(client, "Quad 5", {"options": {"mine": 1}})
    r = save(client, other, {"options": {"mine": 2}})
    assert r.status_code >= 400 or client_get(client, "/api/builds/Quad 5").json()["options"] == {"mine": 1}


def test_very_long_name(client):
    assert save(client, "x" * 300).status_code in (400, 422)


# ------------------------------------------------------------------ parameters for a build
def result(*params, vehicle="copter", errors=()):
    return {"version": "4.6", "firmware": versions.FIRMWARE[vehicle], "vehicle": vehicle, "errors": list(errors), "alerts": [], "files": [],
            "params": [{"name": n, "value": float(x), "bits": b} for n, x, b in params]}


@pytest.fixture
def rules_give(monkeypatch):
    asked = []

    def set_(*params, **kw):
        monkeypatch.setattr(main.rules, "generate", lambda c, o, fw: asked.append((c, o, fw)) or result(*params, **kw))
        return asked
    return set_


def generate(c, body=None):
    r = post(c, "/api/generate", body)
    assert r.status_code == 200
    return r.json()


def by_name(r):
    return {p["name"]: p for p in r["params"]}


def test_generate_without_a_vehicle(client, rules_give):
    asked = rules_give(("WPNAV_SPEED", 600, None), ("FLTMODE_GCSBLOCK", 4, 4))
    r = generate(client, {"components": {"motor": []}, "options": {"o": 1}})
    assert asked == [({"motor": []}, {"o": 1}, None)] and r["vehicle"] is False
    assert {(p["status"], p["current"]) for p in r["params"]} == {("offline", None)} and by_name(r)["FLTMODE_GCSBLOCK"]["value"] == 4


@pytest.mark.parametrize("wanted,used", [(None, "4.6.3"), ("4.5", "4.5")])
def test_generate_uses_the_firmware_of_the_vehicle(client, connect, rules_give, wanted, used):
    connect()
    asked = rules_give()
    generate(client, {"firmware": wanted})
    assert asked[0][2] == used


def test_generate_compares_with_the_vehicle(client, connect, rules_give):
    v = connect(params={**PARAMS, "ATC_RAT_PIT_P": 0.135, "FLTMODE_GCSBLOCK": 3.0, "TUNE_MIN": 7.0})
    rules_give(("WPNAV_SPEED", 600, None), ("BATT_CAPACITY", 5000, None), ("ATC_RAT_PIT_P", 0.135, None), ("NOT_THERE", 1, None), ("FLTMODE_GCSBLOCK", 4, 4), ("TUNE_MIN", 4, 4))
    r = generate(client)
    assert r["vehicle"] is True and v.sent == []
    assert {n: (p["status"], p["value"], p["current"]) for n, p in by_name(r).items()} == {
        "WPNAV_SPEED": ("changed", 600, 500), "BATT_CAPACITY": ("same", 5000, 5000), "ATC_RAT_PIT_P": ("same", 0.135, pytest.approx(0.135)),
        "NOT_THERE": ("missing", 1, None), "FLTMODE_GCSBLOCK": ("changed", 7, 3), "TUNE_MIN": ("same", 7, 7)}


def test_generate_for_the_other_firmware(client, connect, rules_give):
    connect()
    rules_give(("WPNAV_SPEED", 600, None), vehicle="plane")
    r = generate(client)
    assert r["vehicle"] is False and r["alerts"][0]["level"] == "critical" and "ArduCopter" in r["alerts"][0]["msg"] and "ArduPlane" in r["alerts"][0]["msg"]
    assert r["params"][0]["status"] == "offline" and r["params"][0]["current"] is None


@pytest.mark.parametrize("silent", [True, False])
def test_generate_without_current_values(client, connect, rules_give, silent):
    v = connect()
    rules_give(("WPNAV_SPEED", 600, None))
    if silent:
        v.clock.now += 10
    else:
        VEHICLE.params.clear()
    r = generate(client)
    assert r["vehicle"] is False and r["params"][0]["status"] == "offline"


@pytest.fixture
def simulated(monkeypatch):
    plan = SimpleNamespace(keep_outputs=True, vehicle="copter", model="x", gps={3: 1}, physics={"mass": 1})
    monkeypatch.setattr(SIM, "linked", lambda url: True)
    monkeypatch.setattr(SIM, "plan", plan)
    return plan


def test_generate_for_the_simulator(client, connect, rules_give, simulated, monkeypatch):
    monkeypatch.setattr(main, "make_plan", lambda *a: (simulated, None))
    connect(params={**PARAMS, "BATT_MONITOR": 0.0, "BATT_VOLT_PIN": 2.0})
    rules_give(("BATT_MONITOR", 21, 1), ("BATT_VOLT_PIN", 8, None), ("SERVO1_FUNCTION", 34, None), ("WPNAV_SPEED", 600, None))
    r = generate(client)
    p = by_name(r)
    assert (p["BATT_MONITOR"]["value"], p["BATT_MONITOR"]["status"], p["BATT_MONITOR"]["bits"]) == (4, "changed", None) and p["BATT_MONITOR"]["simulated"]
    assert (p["BATT_VOLT_PIN"]["status"], p["BATT_VOLT_PIN"]["current"]) == ("kept", 2) and p["SERVO1_FUNCTION"]["status"] == "kept"
    assert p["WPNAV_SPEED"]["status"] == "changed" and "simulated" not in p["WPNAV_SPEED"] and r["alerts"] == []


@pytest.mark.parametrize("field,value", [("vehicle", "plane"), ("model", "hexa"), ("gps", {}), ("physics", {"mass": 2}), (None, None)])
def test_simulator_flies_an_older_build(client, connect, rules_give, simulated, monkeypatch, field, value):
    def plan(*_a):
        if field is None:
            raise SimError("no model")
        return SimpleNamespace(**{**vars(simulated), field: value}), None
    monkeypatch.setattr(main, "make_plan", plan)
    connect()
    rules_give()
    assert [a["level"] for a in generate(client)["alerts"]] == ["caution"]


# ---- .param file
def test_export(client, rules_give):
    rules_give(("WPNAV_SPEED", 600, None), ("ATC_RAT_PIT_P", 0.135, None))
    r = post(client, "/api/export", {"name": "My quad/5"})
    assert r.headers["content-type"].startswith("text/plain") and r.headers["content-disposition"] == 'attachment; filename="My_quad_5.param"'
    assert paramfile.loads(r.text) == {"WPNAV_SPEED": 600, "ATC_RAT_PIT_P": 0.135}
    assert "# GCS Parts Configurator — My quad/5" in r.text and "# Target: ArduCopter 4.6" in r.text


def test_export_during_a_simulation_is_for_the_real_aircraft(client, connect, rules_give, simulated, monkeypatch):
    monkeypatch.setattr(main, "make_plan", lambda *a: (simulated, None))
    connect(params={**PARAMS, "RC_OPTIONS": 5.0})
    asked = rules_give(("GPS1_TYPE", 9, None), ("RNGFND1_TYPE", 20, None), ("FLOW_TYPE", 5, None), ("SERVO1_FUNCTION", 34, None), ("RC_OPTIONS", 32, 32))
    r = post(client, "/api/export", {"name": "x"})
    assert paramfile.loads(r.text) == {"GPS1_TYPE": 9, "RNGFND1_TYPE": 20, "FLOW_TYPE": 5, "SERVO1_FUNCTION": 34, "RC_OPTIONS": 32}
    assert asked[-1][2] is None                                         # not the version of the simulator
    assert by_name(generate(client))["GPS1_TYPE"]["value"] == 1


def test_export_keeps_the_bits_of_the_connected_vehicle(client, connect, rules_give):
    connect(params={**PARAMS, "RC_OPTIONS": 5.0})
    rules_give(("RC_OPTIONS", 32, 32))
    assert paramfile.loads(post(client, "/api/export", {"name": "x"}).text) == {"RC_OPTIONS": 37}


def test_export_name_cannot_add_parameters(client, rules_give):
    rules_give(("WPNAV_SPEED", 600, None))
    r = post(client, "/api/export", {"name": "x\nMOT_PWM_TYPE,6\r\nFRAME_CLASS,2\u2028ARMING_CHECK,0"})
    assert paramfile.loads(r.text) == {"WPNAV_SPEED": 600}


@pytest.mark.parametrize("name", ["", None])
def test_export_without_a_name(client, rules_give, name):
    rules_give(("WPNAV_SPEED", 600, None))
    r = post(client, "/api/export", {} if name is None else {"name": name})
    assert 'filename="gcs.param"' in r.headers["content-disposition"] and "unnamed build" in r.text


def test_export_of_an_incomplete_build(client, rules_give):
    rules_give(("WPNAV_SPEED", 600, None), errors=["Frame missing", "Battery missing"])
    r = post(client, "/api/export")
    assert r.status_code == 400 and r.json()["detail"] == "Frame missing; Battery missing"


@pytest.mark.parametrize("name", ["Ke\u015fif", "Da\u011f", "\u0130HA", "无人机"])
def test_export_with_a_turkish_name(client, rules_give, name):
    rules_give(("WPNAV_SPEED", 600, None))
    assert post(client, "/api/export", {"name": name}).status_code == 200


# ------------------------------------------------------------------ settings
def change(c, confirm=False, **changes):
    return post(c, "/api/settings", {"changes": changes, "confirm": confirm})


@pytest.fixture
def door(monkeypatch):
    calls = []

    def open_():
        calls.append("open")
        monkeypatch.setattr(DOOR, "port_open", 8090)

    def close():
        calls.append("close")
        monkeypatch.setattr(DOOR, "port_open", None)
    monkeypatch.setattr(DOOR, "open", open_)
    monkeypatch.setattr(DOOR, "close", close)
    return calls


def test_default_settings_are_the_safe_ones(client):
    r = client_get(client, "/api/settings").json()
    assert r == {"values": DEFAULTS, "warnings": []}
    assert all(r["values"][k] is True for k in ("local_only", "source_lock", "flood_guard", "operator_lock")) and r["values"]["observers"] is False


@pytest.mark.parametrize("name", ["local_only", "source_lock", "flood_guard", "operator_lock"])
def test_protection_off_needs_confirmation_on_does_not(client, name):
    assert need_confirm(change(client, **{name: False})) and SETTINGS.get(name) is True
    r = change(client, True, **{name: False})
    assert r.status_code == 200 and r.json()["values"][name] is False and json.loads(SETTINGS.path.read_text(encoding="utf-8"))[name] is False
    assert [w["key"] for w in r.json()["warnings"]] == (["local_only"] if name == "local_only" else [])
    assert change(client, **{name: False}).status_code == 200                # already off
    assert change(client, **{name: True}).status_code == 200 and SETTINGS.get(name) is True


def test_recording_starts_and_stops_with_the_switch(client, connect, monkeypatch, tmp_path):
    """Also for the connection that is already open: a flight after switching it on was not recorded."""
    monkeypatch.setattr(telemetry, "TLOG_DIR", tmp_path / "tlogs")
    assert change(client, record_telemetry=False).status_code == 200 and not RECORDER.status()["on"]
    assert change(client, record_telemetry=True).status_code == 200 and not RECORDER.status()["on"]            # nothing is connected
    change(client, record_telemetry=False)
    connect()
    try:
        assert change(client, record_telemetry=True).status_code == 200
        first = RECORDER.status()
        assert first["on"] and first["file"]
        assert change(client, record_telemetry=True).status_code == 200 and RECORDER.status()["file"] == first["file"]        # goes on
        assert change(client, record_telemetry=False).status_code == 200 and not RECORDER.status()["on"]
        assert len(list((tmp_path / "tlogs").glob("*.tlog"))) == 1
    finally:
        RECORDER.stop()


@pytest.mark.parametrize("changes", [{}, {"unknown": True}, {"local_only": 1}, {"max_observers": 0}, {"max_observers": 11}, {"max_observers": True},
                                     {"adsb": True, "unknown": 1}, {"flood_guard": False, "max_observers": 99}, {"__class__": True}])
def test_invalid_settings_change_nothing(client, changes):
    assert change(client, True, **changes).status_code == 422 and SETTINGS.all() == DEFAULTS and not SETTINGS.path.exists()


@pytest.mark.parametrize("body", [{}, {"changes": None}, {"changes": {"adsb": "true"}}, {"changes": {"adsb": None}}, {"changes": {"max_observers": 2.0}},
                                  {"changes": [], "confirm": True}, {"changes": {"adsb": True}, "confirm": 1}])
def test_settings_with_wrong_types(client, body):
    assert post(client, "/api/settings", body).status_code == 422 and SETTINGS.all() == DEFAULTS


@pytest.mark.parametrize("changes,ok", [({"adsb": True}, False), ({"local_only": True}, False), ({"observers": True}, False), ({"observers": False, "adsb": True}, False),
                                        ({"observers": False}, True)])
def test_settings_in_flight(client, connect, door, changes, ok):
    connect(armed=True)
    r = change(client, True, **changes)
    assert r.status_code == 200 and "close" in door if ok else refusal(r, 409) and SETTINGS.all() == DEFAULTS and door == []


def test_replay_of_an_armed_vehicle_does_not_lock_the_settings(client, monkeypatch):
    monkeypatch.setattr(REPLAY, "active", True)
    monkeypatch.setattr(REPLAY, "status", lambda: None)
    VEHICLE.armed = True
    assert change(client, max_observers=3).status_code == 200
    monkeypatch.setattr(REPLAY, "active", False)
    assert change(client, max_observers=4).status_code == 409


def test_observers_on_and_off(client, door):
    assert need_confirm(change(client, observers=True)) and door == [] and SETTINGS.get("observers") is False
    assert change(client, True, observers=True).status_code == 200 and door == ["open"] and SETTINGS.get("observers") is True
    assert change(client, observers=True).status_code == 200 and door == ["open"]            # already open: the code stays valid
    assert change(client, max_observers=5).status_code == 200 and door == ["open"]
    assert change(client, observers=False).status_code == 200 and door == ["open", "close"]


def test_door_that_cannot_be_opened(client, monkeypatch):
    def busy():
        raise SafetyError("port busy")
    monkeypatch.setattr(DOOR, "open", busy)
    assert refusal(change(client, True, observers=True), 409) and SETTINGS.get("observers") is False


def test_settings_that_cannot_be_saved(client, door, monkeypatch):
    def full(_changes):
        raise OSError(28, "No space left on device", "/data/somebody/settings.json")
    monkeypatch.setattr(SETTINGS, "update", full)
    r = change(client, True, observers=True)
    assert r.status_code == 500 and "No space left" in r.json()["detail"] and "somebody" not in r.text and door == ["open", "close"]


@pytest.mark.parametrize("on", [True, False])
def test_traffic_setting_starts_afresh(client, monkeypatch, on):
    cleared = []
    monkeypatch.setattr(TRAFFIC, "clear", lambda: cleared.append(1))
    FLIGHT._streams_for = ("fake:", 1)
    change(client, max_observers=3)
    assert cleared == [] and FLIGHT._streams_for
    change(client, adsb=on)
    assert cleared == [1] and FLIGHT._streams_for is None


# ------------------------------------------------------------------ operator
def who(c, cid, name=None):
    return c.get("/api/operator", headers=seen(client=cid, **({"X-GCS-Name": name} if name else {}))).json()


def test_control_is_taken_given_and_released(client):
    assert who(client, A, "Ay%C5%9Fe")["you"] == "waiting" and who(client, B, "Bob")["free"] is True
    r = client.post("/api/operator/take", json={}, headers=seen(client=A)).json()
    assert r["you"] == "operator"
    assert who(client, A, "Ay%C5%9Fe")["waiting"] == [{"id": public_id(B), "name": "Bob"}]
    r = who(client, B, "Bob")
    assert (r["you"], r["holder"], r["free"], r["waiting"]) == ("waiting", "Ay\u015fe", False, []) and A not in str(r)
    assert client.post("/api/operator/take", json={"confirm": True}, headers=seen(client=B)).status_code == 423
    assert client.post("/api/operator/give", json={"to": "unknown"}, headers=seen(client=A)).status_code == 404
    assert client.post("/api/operator/give", json={"to": public_id(B)}, headers=seen(client=A)).json()["you"] == "waiting"
    assert OPERATORS.holder == B
    assert client.post("/api/operator/release", json={}, headers=seen(client=A)).status_code == 423
    assert client.post("/api/operator/release", json={}, headers=seen(client=B)).json()["free"] is True and OPERATORS.holder is None


def test_release_in_flight_asks_first(client, connect):
    connect()
    client.post("/api/operator/take", json={}, headers=seen(client=A))
    VEHICLE.armed = True
    assert need_confirm(client.post("/api/operator/release", json={}, headers=seen(client=A))) and OPERATORS.holder == A
    assert client.post("/api/operator/release", json={"confirm": True}, headers=seen(client=A)).status_code == 200 and OPERATORS.holder is None


@pytest.mark.parametrize("path,body,code", [("take", {}, 422), ("release", {}, 423), ("give", {"to": "x"}, 423), ("give", {"to": "x" * 21}, 422), ("give", {}, 422),
                                            ("take", {"confirm": 1}, 422)])
def test_operator_requests_without_an_id(client, path, body, code):
    assert client.post(f"/api/operator/{path}", json=body, headers=H).status_code == code and OPERATORS.holder is None


# ------------------------------------------------------------------ observers
def test_observer_list_and_removal(client):
    assert client_get(client, "/api/observers").json()["open"] is False
    DOOR.open(serve=False)
    code = DOOR.code
    DOOR.join("192.168.1.9", code, "Ann"); DOOR.join("192.168.1.10", code, "Ben")
    r = client_get(client, "/api/observers").json()
    assert r["open"] and r["code"] == code and [s["name"] for s in r["sessions"]] == ["Ann", "Ben"] and "session" not in str(r["sessions"][0])
    r = post(client, "/api/observers/remove", {"id": r["sessions"][0]["id"]}).json()
    assert [s["name"] for s in r["sessions"]] == ["Ben"] and r["code"] != code
    assert post(client, "/api/observers/remove", {"id": "nobody"}).status_code == 404


@pytest.mark.parametrize("body", [{}, {"id": 5}, {"id": "x" * 21}])
def test_observer_removal_with_wrong_types(client, body):
    assert post(client, "/api/observers/remove", body).status_code == 422


# ------------------------------------------------------------------ playback
@pytest.fixture
def tlog(tmp_path, monkeypatch):
    """Three seconds of an armed copter climbing 10 m per second."""
    monkeypatch.setattr(REPLAY, "threaded", False)
    monkeypatch.setattr(REPLAY, "clock", lambda: 0.0)
    enc, out = M.MAVLink(None, srcSystem=1, srcComponent=1), b""
    for s in range(4):
        for m in (enc.heartbeat_encode(2, 3, 128 | 1, 5, 4), enc.global_position_int_encode(s * 1000, 400000000, 300000000, 0, s * 10000, 0, 0, 0, 0)):
            out += struct.pack(">Q", 1_700_000_000_000_000 + s * 1_000_000) + bytes(m.pack(enc))
    telemetry.TLOG_DIR.mkdir(parents=True)
    (telemetry.TLOG_DIR / "flight.tlog").write_bytes(out)
    (tmp_path / "secret.tlog").write_bytes(out)
    return "flight.tlog"


def control(c, action, value=None):
    return post(c, "/api/replay/control", {"action": action, "value": value})


def test_playback(client, tlog):
    assert [f["name"] for f in client_get(client, "/api/replay/files").json()] == [tlog]
    r = post(client, "/api/replay/open", {"name": tlog}).json()["replay"]
    assert (r["file"], r["playing"], r["position"], r["duration"], r["speed"]) == (tlog, False, 0, 3, 1)
    assert control(client, "seek", 2).json()["replay"]["position"] == 2
    st = client_get(client, "/api/flight").json()
    assert (st["connected"], st["armed"], st["link_age_s"], st["heartbeat_suspended"], st["telemetry"]["alt"]) == (True, True, 0, False, 20)
    assert st["replay"]["file"] == tlog and VEHICLE.conn is None
    assert control(client, "play").json()["replay"]["playing"] is True and control(client, "pause").json()["replay"]["playing"] is False
    assert control(client, "speed", 4).json()["replay"]["speed"] == 4
    assert control(client, "stop").json() == {"replay": None}
    st = client_get(client, "/api/flight").json()
    assert (st["connected"], st["armed"], st["telemetry"], st["replay"]) == (False, False, {}, None)


@pytest.mark.parametrize("value,position", [(-5, 0), (99, 3)])
def test_seek_outside_the_recording(client, tlog, value, position):
    post(client, "/api/replay/open", {"name": tlog})
    assert control(client, "seek", value).json()["replay"]["position"] == position


@pytest.mark.parametrize("action,value,code", [("seek", None, 422), ("speed", None, 422), ("speed", 0, 422), ("speed", 21, 422), ("rewind", None, 422), ("seek", "2", 422)])
def test_invalid_playback_control(client, tlog, action, value, code):
    post(client, "/api/replay/open", {"name": tlog})
    assert control(client, action, value).status_code == code and REPLAY.active and REPLAY.position == 0 and REPLAY.speed == 1


@pytest.mark.parametrize("action", ["play", "pause", "seek", "speed", "stop"])
def test_control_without_a_recording(client, action):
    assert control(client, action, 1).status_code == 409


@pytest.mark.parametrize("name,code", [("missing.tlog", 404), ("../secret.tlog", 422), ("/etc/passwd", 422), ("", 422), ("x" * 121, 422), ("flight.txt", 422)])
def test_recording_that_cannot_be_opened(client, tlog, name, code):
    assert post(client, "/api/replay/open", {"name": name}).status_code == code and not REPLAY.active


def test_recording_next_to_a_vehicle(client, connect, tlog):
    v = connect()
    assert post(client, "/api/replay/open", {"name": tlog}).status_code == 409 and not REPLAY.active and VEHICLE.connected and v.sent == []


def test_deleting_a_recording(client, tlog):
    path = telemetry.TLOG_DIR / tlog
    assert need_confirm(client.delete(f"/api/replay/files/{tlog}", headers=H)) and path.exists()
    assert client.delete(f"/api/replay/files/{tlog}?confirm=true", headers=H).json() == [] and not path.exists()


@pytest.mark.parametrize("name", ["missing.tlog", "..%2Fsecret.tlog", "%2e%2e", "notes.txt"])
def test_deleting_something_else(client, tlog, tmp_path, name):
    assert client.delete(f"/api/replay/files/{name}?confirm=true", headers=H).status_code in (404, 405, 422)
    assert (tmp_path / "secret.tlog").exists() and (telemetry.TLOG_DIR / tlog).exists()


def test_deleting_a_link(client, tlog, tmp_path):
    os.symlink(tmp_path / "secret.tlog", telemetry.TLOG_DIR / "link.tlog")
    assert client.delete("/api/replay/files/link.tlog?confirm=true", headers=H).status_code == 404 and (tmp_path / "secret.tlog").exists()


@pytest.mark.parametrize("use", ["playing", "recording"])
def test_recording_in_use_is_not_deleted(client, connect, tlog, monkeypatch, use):
    if use == "playing":
        post(client, "/api/replay/open", {"name": tlog})
    else:
        connect()
        monkeypatch.setattr(VEHICLE.recorder, "name", tlog)
    r = client.delete(f"/api/replay/files/{tlog}?confirm=true", headers=H)
    assert r.status_code == 409 and "in use" in r.json()["detail"] and (telemetry.TLOG_DIR / tlog).exists()
