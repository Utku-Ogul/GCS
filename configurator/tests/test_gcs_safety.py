"""GCS safety tests — the scenarios in tests/safety/gcs_security.yaml and host_client.yaml.

The scenarios were written by agents that never saw the code; every test carries the scenario id in its name.
Instead of a real vehicle the fake one in tests/fakes.py is used (the MAVLink messages sent are recorded).
"""
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app import safety
from app.flight import FLIGHT
from app.main import app
from app.safety import PRESENCE
from app.vehicle import VEHICLE
from fakes import fake_vehicle

H = {"X-GCS-Request": "1"}           # the header the browser application sends with every write request
SAFETY = Path(__file__).parent / "safety"


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def fresh():
    """Like the real flight screen: the mode the operator saw + a fresh telemetry age."""
    return {"X-GCS-Seen-Mode": str(FLIGHT.mode), "X-GCS-Seen-Age-Ms": "100"}


def post(c, path, body=None, headers=None, **kw):
    return c.post(path, json=body or {}, headers={**H, **fresh(), **(headers or {})}, **kw)


def cmds(mav):
    return mav.commands()


def test_scenario_files_are_valid():
    ids = set()
    for f in ("gcs_security.yaml", "host_client.yaml"):
        d = yaml.safe_load((SAFETY / f).read_text(encoding="utf-8"))
        for s in d["scenarios"]:
            assert s["id"] not in ids
            ids.add(s["id"])
            assert s.get("expected"), s["id"]
    assert len(ids) >= 40


# ------------------------------------------------------------------ gcs: param_write_while_armed_in_flight
def test_param_write_while_armed_needs_confirm(client):
    with fake_vehicle(armed=True, mode="LOITER", alt=20) as mav:
        r = post(client, "/api/vehicle/param", {"name": "WPNAV_SPEED", "value": 600})
        assert r.status_code == 409 and r.json()["detail"]["need_confirm"]
        assert not [s for s in mav.sent if s[0] == "param_set_send"]
        r = post(client, "/api/vehicle/param", {"name": "WPNAV_SPEED", "value": 600, "confirm": True})
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("name", ["FRAME_CLASS", "SERVO1_FUNCTION"])
def test_frame_class_change_in_flight_refused_even_with_confirm(client, name):
    """gcs: frame_class_change_in_flight — never change the frame/motor mapping in flight"""
    with fake_vehicle(armed=True, alt=20) as mav:
        r = post(client, "/api/vehicle/param", {"name": name, "value": 2, "confirm": True})
        assert r.status_code == 409
        assert not [s for s in mav.sent if s[0] == "param_set_send"]


@pytest.mark.parametrize("val", ["NaN", "Infinity"])
def test_param_write_rejects_nan(client, val):
    with fake_vehicle() as mav:
        r = client.post("/api/vehicle/param", content=f'{{"name":"WPNAV_SPEED","value":{val}}}',
                        headers={**H, "Content-Type": "application/json"})
        assert r.status_code in (409, 422)
        assert not [s for s in mav.sent if s[0] == "param_set_send"]


def test_param_write_unknown_name(client):
    with fake_vehicle():
        assert post(client, "/api/vehicle/param", {"name": "NO_SUCH_PARAM", "value": 1}).status_code == 404


def test_bulk_write_refused_while_armed(client):
    with fake_vehicle(armed=True, alt=10) as mav:
        r = post(client, "/api/vehicle/write", {"params": [{"name": "WPNAV_SPEED", "value": 600}]})
        assert r.status_code == 409
        assert not [s for s in mav.sent if s[0] == "param_set_send"]


# ------------------------------------------------------------------ gcs: arm_while_params_loading
def test_arm_and_takeoff_blocked_while_params_loading(client):
    with fake_vehicle(loading=True, mode="GUIDED") as mav:
        assert post(client, "/api/flight/arm", {"arm": True}).status_code == 409
        assert post(client, "/api/flight/takeoff", {"alt": 10}).status_code == 409
        assert post(client, "/api/vehicle/param", {"name": "WPNAV_SPEED", "value": 600}).status_code == 409
        assert 400 not in cmds(mav) and 22 not in cmds(mav)


# ------------------------------------------------------------------ gcs: reboot_and_calibration_while_armed
@pytest.mark.parametrize("cmd,params", [(241, [1]), (241, [0, 0, 0, 0, 1]), (42424, [0]), (246, [1]), (42429, [1])])
def test_reboot_and_calibration_refused_while_armed(client, cmd, params):
    with fake_vehicle(armed=True, alt=15) as mav:
        assert post(client, "/api/flight/command", {"command": cmd, "params": params}).status_code == 409
        assert cmd not in cmds(mav)


def test_calibration_allowed_on_ground(client):
    with fake_vehicle(armed=False) as mav:
        assert post(client, "/api/flight/command", {"command": 241, "params": [0, 0, 1]}).status_code == 200
        assert 241 in cmds(mav)


def test_force_reboot_magic_never_from_ui(client):
    with fake_vehicle(armed=False) as mav:
        r = post(client, "/api/flight/command", {"command": 246, "params": [1, 0, 0, 0, 0, 20190226]})
        assert r.status_code == 403      # MAVLink and ArduPilot (handle_preflight_reboot): the force value is parameter 6
        r = post(client, "/api/flight/command", {"command": 246, "params": [20190226]})
        assert r.status_code == 403
        assert cmds(mav).count(246) == 0
        r = post(client, "/api/flight/command", {"command": 246, "params": [1]})
        assert r.status_code == 200 and cmds(mav).count(246) == 1


# ------------------------------------------------------------------ gcs: disarm_in_flight
def test_disarm_in_flight_is_plain_and_force_only_via_emergency(client):
    with fake_vehicle(armed=True, alt=30) as mav:
        # no forced disarm through the general command channel
        assert post(client, "/api/flight/command", {"command": 400, "params": [0, 21196]}).status_code == 403
        # normal disarm: sent without the force flag (the vehicle refuses when airborne)
        post(client, "/api/flight/arm", {"arm": False})
        arm_cmds = [a for n, a in mav.sent if n == "command_long_send" and a[2] == 400]
        assert arm_cmds and all(int(a[5]) != 21196 for a in arm_cmds)
        # emergency stop: only if the phrase is typed exactly
        assert post(client, "/api/flight/emergency-stop", {"confirm": "yes"}).status_code == 422
        assert post(client, "/api/flight/emergency-stop", {"confirm": "STOP MOTORS"}).status_code == 200
        forced = [a for n, a in mav.sent if n == "command_long_send" and a[2] == 400 and int(a[5]) == 21196]
        assert len(forced) == 1


# ------------------------------------------------------------------ gcs: empty_mission_then_auto / invalid coordinates
def _no_mission_io(monkeypatch, store):
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items: store.setdefault("up", items) and len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda: {"items": store.get("up", [])})


def test_empty_mission_upload_refused(client, monkeypatch):
    store = {}
    _no_mission_io(monkeypatch, store)
    with fake_vehicle():
        assert post(client, "/api/flight/mission", {"items": []}).status_code == 422
        assert "up" not in store


@pytest.mark.parametrize("item,code", [
    ({"command": 16, "lat": 91, "lon": 30, "alt": 20}, 422),
    ({"command": 16, "lat": 40, "lon": 181, "alt": 20}, 422),
    ({"command": 16, "lat": 0, "lon": 0, "alt": 20}, 422),                      # 0,0 = no position entered
    ({"command": 16, "lat": 40.001, "lon": 30.001, "alt": -5}, 422),            # negative relative altitude
    ({"command": 16, "lat": 40.001, "lon": 30.001, "alt": 900}, 409),           # above the limit → confirmation
    ({"command": 16, "lat": 41.0, "lon": 30.0, "alt": 50}, 409),                # 111 km from home → confirmation
    ({"command": 16, "lat": "abc", "lon": 30, "alt": 20}, 422),
])
def test_mission_invalid_coordinates(client, monkeypatch, item, code):
    store = {}
    _no_mission_io(monkeypatch, store)
    with fake_vehicle():
        r = post(client, "/api/flight/mission", {"items": [{"command": 22, "alt": 10}, item]})
        assert r.status_code == code, r.text
        assert "up" not in store


def test_mission_far_waypoint_with_confirm_uploads_and_verifies(client, monkeypatch):
    store = {}
    _no_mission_io(monkeypatch, store)
    items = [{"command": 22, "alt": 10, "lat": 0, "lon": 0}, {"command": 16, "lat": 40.1, "lon": 30.0, "alt": 50},
             {"command": 20}]
    with fake_vehicle():
        r = post(client, "/api/flight/mission", {"items": items, "confirm": True})
        assert r.status_code == 200 and r.json()["verified"] and r.json()["warnings"]


def test_mission_upload_not_verified_when_readback_differs(client, monkeypatch):
    """gcs: mission_upload_interrupted — 'not verified' if the mission read back differs"""
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items: len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda: {"items": [{"command": 22, "alt": 10}]})
    with fake_vehicle():
        r = post(client, "/api/flight/mission", {"items": [{"command": 22, "alt": 10},
                                                           {"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20}]})
        assert r.status_code == 200 and r.json()["verified"] is False


def test_mission_change_during_auto_needs_confirm(client, monkeypatch):
    """host: stale_plan_tab_overwrites_vehicle_mission"""
    store = {}
    _no_mission_io(monkeypatch, store)
    with fake_vehicle(armed=True, mode="AUTO", alt=30):
        items = [{"command": 22, "alt": 10}, {"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20}]
        assert post(client, "/api/flight/mission", {"items": items}).status_code == 409
        assert client.delete("/api/flight/mission", headers=H).status_code == 409
        assert "up" not in store


# ------------------------------------------------------------------ gcs: set_current_wp_out_of_range
@pytest.mark.parametrize("seq,code", [(0, 422), (-1, 422), (6, 422), (99, 422), (3, 200), (5, 200)])
def test_set_current_bounds(client, seq, code):
    with fake_vehicle(mission_total=5) as mav:
        assert post(client, "/api/flight/mission/current", {"seq": seq}).status_code == code
        assert (code == 200) == (len([s for s in mav.sent if s[0] in ("mission_set_current_send", "command_long_send")]) > 0)


# ------------------------------------------------------------------ gcs: takeoff_altitude_invalid
@pytest.mark.parametrize("alt,code", [(0, 422), (-10, 422), (0.5, 422), (500, 409), (10, 200)])
def test_takeoff_altitude(client, alt, code):
    with fake_vehicle(armed=True, mode="GUIDED"):
        assert post(client, "/api/flight/takeoff", {"alt": alt}).status_code == code


def test_takeoff_respects_fence_alt(client):
    params = {"FENCE_ENABLE": 1.0, "FENCE_TYPE": 7.0, "FENCE_ALT_MAX": 60.0}
    with fake_vehicle(armed=True, mode="GUIDED", params=params):
        assert post(client, "/api/flight/takeoff", {"alt": 80}).status_code == 409
        assert post(client, "/api/flight/takeoff", {"alt": 50}).status_code == 200


# ------------------------------------------------------------------ gcs: goto_far_and_set_home_far
def test_goto_far_needs_confirm(client):
    with fake_vehicle(armed=True, mode="GUIDED", alt=20) as mav:
        assert post(client, "/api/flight/goto", {"lat": 40.05, "lon": 30.0, "alt": 20}).status_code == 409
        assert post(client, "/api/flight/goto", {"lat": 0, "lon": 0, "alt": 20, "confirm": True}).status_code == 422
        assert post(client, "/api/flight/goto", {"lat": 40.002, "lon": 30.0, "alt": 0}).status_code == 422
        assert not [s for s in mav.sent if "position_target" in s[0]]
        assert post(client, "/api/flight/goto", {"lat": 40.002, "lon": 30.0, "alt": 20}).status_code == 200


def test_set_home_far_needs_confirm(client):
    with fake_vehicle() as mav:
        r = post(client, "/api/flight/command", {"command": 179, "params": [0, 0, 0, 0, 41.0, 30.0, 0]})
        assert r.status_code == 409 and 179 not in cmds(mav)
        r = post(client, "/api/flight/command", {"command": 179, "params": [0, 0, 0, 0, 41.0, 30.0, 0], "confirm": True})
        assert r.status_code == 200


# ------------------------------------------------------------------ host: hidden_tab_stale_telemetry_command / two_tabs
def test_stale_view_command_rejected_but_safe_modes_allowed(client):
    with fake_vehicle(armed=True, mode="RTL", alt=30) as mav:
        stale = {"X-GCS-Seen-Mode": "AUTO", "X-GCS-Seen-Age-Ms": "200"}
        assert post(client, "/api/flight/mission/start", headers=stale).status_code == 409   # the mode has changed
        old = {"X-GCS-Seen-Mode": "RTL", "X-GCS-Seen-Age-Ms": "8000"}
        assert post(client, "/api/flight/goto", {"lat": 40.001, "lon": 30, "alt": 20}, headers=old).status_code == 409
        # switching to a safe mode is allowed even from a stale screen
        assert post(client, "/api/flight/mode", {"mode": "LAND"}, headers=old).status_code == 200
        assert post(client, "/api/flight/mode", {"mode": "GUIDED"}, headers=old).status_code == 409


# ------------------------------------------------------------------ gcs: csrf / dns rebinding / lan exposure
def test_csrf_without_header_rejected(client):
    with fake_vehicle(armed=False) as mav:
        r = client.post("/api/flight/arm", json={"arm": True})       # "simple" request from another site
        assert r.status_code == 403 and 400 not in cmds(mav)


def test_csrf_foreign_origin_rejected(client):
    with fake_vehicle() as mav:
        r = post(client, "/api/flight/arm", {"arm": True}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403 and 400 not in cmds(mav)
        r = post(client, "/api/flight/arm", {"arm": True}, headers={"Origin": "http://127.0.0.1:8080"})
        assert r.status_code == 200


def test_dns_rebinding_host_rejected(client):
    assert client.get("/api/flight", headers={"Host": "attacker.example:8080"}).status_code == 421
    assert client.get("/api/flight", headers={"Host": "localhost:8080"}).status_code == 200


def test_lan_client_needs_token(monkeypatch):
    c = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.168.1.50", 5555))
    monkeypatch.delenv("GCS_TOKEN", raising=False)
    assert c.get("/api/flight").status_code == 403
    monkeypatch.setenv("GCS_TOKEN", "s3cret-test")
    assert c.get("/api/flight").status_code == 401
    assert c.get("/api/flight", headers={"X-GCS-Token": "s3cret-test"}).status_code == 200


def test_security_headers(client):
    r = client.get("/")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"


def test_server_binds_loopback_by_default():
    script = (Path(__file__).resolve().parents[1] / "scripts" / "configurator.sh")
    if not script.exists():
        script = Path(__file__).resolve().parents[2] / "scripts" / "configurator.sh"
    assert "127.0.0.1" in script.read_text(encoding="utf-8")


# ------------------------------------------------------------------ gcs: xss_from_vehicle_strings
def test_frontend_escapes_vehicle_strings():
    web = Path(__file__).resolve().parents[1] / "web"
    fly = (web / "fly.js").read_text(encoding="utf-8")
    assert "`<option>${m}</option>`" not in fly
    assert "esc(x.text)" in fly


# ------------------------------------------------------------------ gcs: two_gcs_and_wrong_sysid
def test_other_gcs_is_detected(client):
    from pymavlink import mavutil
    M = mavutil.mavlink
    with fake_vehicle():
        hb = M.MAVLink_heartbeat_message(M.MAV_TYPE_GCS, M.MAV_AUTOPILOT_INVALID, 0, 0, 0, 3)
        hb._header = M.MAVLink_header(0, 0, 0, srcSystem=200, srcComponent=190)
        VEHICLE._handle(hb)
        try:
            assert client.get("/api/flight").json()["other_gcs"] == [200]
        finally:
            VEHICLE.other_gcs.clear()


# ------------------------------------------------------------------ host: browser_closed_* / network loss
def test_heartbeat_stops_when_no_operator(monkeypatch, client):
    """When the browser closes the server stops the GCS heartbeat within PRESENCE_TIMEOUT → GCS failsafe on the vehicle."""
    monkeypatch.setattr(safety, "PRESENCE_TIMEOUT_S", 0.3)
    client.get("/api/flight", headers=H)
    assert PRESENCE.active()
    st = client.get("/api/flight", headers=H).json()
    assert st["operator_present"] is True
    time.sleep(0.4)
    assert not PRESENCE.active()


def test_heartbeat_loop_sends_only_with_operator(monkeypatch):
    """vehicle._heartbeat_loop: heartbeat_send is not called without an operator."""
    from fakes import FakeConn, FakeMav

    mav = FakeMav()
    saved = VEHICLE.conn
    VEHICLE.conn = FakeConn(mav)
    VEHICLE._stop.clear()
    monkeypatch.setattr(safety, "PRESENCE_TIMEOUT_S", 0.2)
    import threading
    try:
        PRESENCE._last = None
        t = threading.Thread(target=VEHICLE._heartbeat_loop, args=(VEHICLE.conn,), daemon=True); t.start()
        time.sleep(0.3)
        assert not [s for s in mav.sent if s[0] == "heartbeat_send"]
        PRESENCE.seen()
        time.sleep(0.15)
        assert [s for s in mav.sent if s[0] == "heartbeat_send"]
    finally:
        VEHICLE._stop.set(); t.join(1); VEHICLE.conn = saved


def test_no_command_sent_when_client_disappears(client):
    """host: browser_closed_during_* — the server does not send mode/arm/disarm by itself."""
    with fake_vehicle(armed=True, mode="AUTO", alt=30) as mav:
        client.get("/api/flight")
        time.sleep(0.05)
        assert not [s for s in mav.sent if s[0] in ("command_long_send", "set_mode_send", "rc_channels_override_send")]


def test_presence_uses_monotonic_clock(monkeypatch):
    """host: clock_jump_breaks_timeouts — a system clock jump does not break the presence/link times"""
    PRESENCE.seen()
    monkeypatch.setattr(time, "time", lambda: 0.0)        # the clock jumped to 1970
    assert PRESENCE.active()
    with fake_vehicle():
        assert VEHICLE.connected


def test_jobs_endpoint_survives_reload(client):
    """host: reload_during_parameter_write — the job state is on the server and can be queried after a page reload"""
    r = client.get("/api/vehicle/jobs")
    assert r.status_code == 200 and isinstance(r.json(), list)


# ------------------------------------------------------------------ host: client-side checks (statik)
def test_client_resilience_features_present():
    web = Path(__file__).resolve().parents[1] / "web"
    fly, util, plan = ((web / f).read_text(encoding="utf-8") for f in ("fly.js", "util.js", "plan.js"))
    assert "beforeunload" in fly                      # browser_closed_while_armed_on_ground
    assert "visibilitychange" in fly                  # hidden_tab_stale_telemetry_command
    assert "performance.now()" in fly                 # clock_jump_breaks_timeouts (client)
    assert "if (polling) return" in fly               # cpu_overload / server_frozen: istekler birikmez
    assert "AbortSignal.timeout" in util              # server_crash_in_flight: the request does not hang
    assert "catch" in util and "loadJSON" in plan     # localstorage_corrupt_or_cleared_plan
    assert "link-banner" in (web / "fly.html").read_text(encoding="utf-8")   # critical_alert_hidden_by_zoom: fixed band


def test_param_range_check_accepts_list_metadata():
    """The metadata range comes as a list ([800, 2200]); it used to be taken for text and the check was silently skipped."""
    import pytest as _pt
    from app import safety
    with _pt.raises(safety.SafetyError) as e:
        safety.check_param_write("RC1_MIN", 5000.0, False, {"r": [800.0, 2200.0]}, False, True)
    assert e.value.need_confirm
    safety.check_param_write("RC1_MIN", 1000.0, False, {"r": [800.0, 2200.0]}, False, True)
    safety.check_param_write("RC1_MIN", 5000.0, False, {"r": [800.0, 2200.0]}, True, True)   # passes with confirmation
    with _pt.raises(safety.SafetyError):
        safety.check_param_write("X", 5.0, False, {"r": "0..2"}, False, True)


def test_connect_rejects_unknown_baud_and_lists_ports():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    h = {"X-GCS-Request": "1"}
    r = c.post("/api/vehicle/connect", json={"url": "/dev/ttyACM0", "baud": 12345}, headers=h)
    assert r.status_code == 422
    r = c.post("/api/vehicle/connect", json={"url": "/dev/ttyACM0", "baud": "57600"}, headers=h)
    assert r.status_code == 422                    # strict type: a text baud is not accepted
    ports = c.get("/api/vehicle/ports", headers=h).json()
    assert isinstance(ports, list) and all({"device", "description", "hint"} <= set(p) for p in ports)
