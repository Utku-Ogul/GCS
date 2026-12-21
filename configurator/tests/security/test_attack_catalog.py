"""Attack catalog (tests/security/attacks.yaml) — 39 attacks written by a Codex agent that never saw the code.

Every attack maps to a concrete test here / in another test file, or is marked as a
"known risk / out of scope" with a reason. If a new attack is added to the catalog, test_every_attack_is_mapped
turns red, so somebody has to look at it.
"""
import json
import re
import stat
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pymavlink import mavutil

from app import main
from app.main import app
from app.vehicle import VEHICLE
from fakes import fake_vehicle

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
WEB = ROOT / "web"
H = {"X-GCS-Request": "1"}
M = mavutil.mavlink

# attack id -> "file::test" (evidence) or "RISK: ..." / "N/A: ..." (reason)
MAP = {
    "csrf_form": "tests/test_gcs_safety.py::test_csrf_without_header_rejected",
    "csrf_text_plain": "test_attack_catalog.py::test_text_plain_and_form_bodies_rejected",
    "csrf_opaque": "tests/test_gcs_safety.py::test_csrf_foreign_origin_rejected",
    "dns_rebinding": "tests/test_gcs_safety.py::test_dns_rebinding_host_rejected",
    "host_override": "test_attack_catalog.py::test_forwarded_headers_not_trusted",
    "cors_read": "test_attack_catalog.py::test_no_cors_grant",
    "mass_assignment": "test_attack_catalog.py::test_unknown_fields_cannot_set_state",
    "type_confusion": "tests/test_fuzz_api.py::test_api_never_500 (strict validation: 'false'/0 do not pass as a bool)",
    "numeric_bounds": "tests/test_gcs_safety.py::test_param_write_rejects_nan + test_takeoff_altitude",
    "file_escape": "test_attack_catalog.py::test_build_name_traversal",
    "http_desync": "test_attack_catalog.py::test_chunked_and_oversized_bodies_rejected",
    "client_race": "RISK: if two clients write at the same time the last one wins; writing while ARMED and "
                   "changing the mission in AUTO need confirmation. The full solution (control lock / "
                   "revision) is on the to-do list",
    "header_split": "test_attack_catalog.py::test_export_filename_no_header_injection",
    "status_xss": "tests/test_gcs_safety.py::test_frontend_escapes_vehicle_strings",
    "param_xss": "test_attack_catalog.py::test_param_panel_escapes",
    "mission_xss": "tests/security/redteam/test_redteam_static_web.py::test_rt05_plan_waypoint_fields_are_escaped",
    "clickjacking": "tests/test_gcs_safety.py::test_security_headers",
    "storage_poison": "test_attack_catalog.py::test_plan_storage_is_sanitized",
    "camera_url": "test_attack_catalog.py::test_camera_url_scheme_checked",
    "udp_injection": "tests/security/test_signing.py::test_with_key_only_correctly_signed_packets_accepted",
    "heartbeat_spoof": "test_attack_catalog.py::test_spoofed_autopilot_does_not_switch_target",
    "gcs_impersonation": "tests/test_gcs_safety.py::test_other_gcs_is_detected",
    "link_replay": "tests/security/test_signing.py::test_replay_of_old_signed_packet_rejected",
    "sysid_collision": "test_attack_catalog.py::test_spoofed_autopilot_does_not_switch_target",
    "malformed_link": "test_attack_catalog.py::test_bad_messages_do_not_break_reader",
    "signing_regression": "tests/security/test_signing.py::test_enable_signing_rolls_back_if_vehicle_ignores_key",
    "lan_exposure": "tests/test_gcs_safety.py::test_server_binds_loopback_by_default + test_lan_client_needs_token",
    "backup_access": "test_attack_catalog.py::test_saved_files_owner_only",
    "log_forgery": "test_attack_catalog.py::test_statustext_newlines_do_not_forge_lines",
    "cdn_script": "tests/security/redteam/test_redteam_static_web.py::test_rt04_cdn_scripts_have_subresource_integrity",
    "body_limit": "test_attack_catalog.py::test_chunked_and_oversized_bodies_rejected",
    "multipart_limits": "N/A: no endpoint accepts multipart/form-data (JSON only)",
    "link_flood": "RISK: a crude UDP flood slows the read loop; the heartbeat is timed separately, a crude "
                  "rate limit is on the to-do list",
    "stale_view": "tests/security/redteam/test_redteam_presence_and_view.py::test_rt02_stale_view_required_for_dangerous_command",
    "partial_params": "tests/test_gcs_safety.py::test_arm_and_takeoff_blocked_while_params_loading",
    "airborne_disarm": "tests/test_gcs_safety.py::test_disarm_in_flight_is_plain_and_force_only_via_emergency",
    "auto_overwrite": "tests/test_gcs_safety.py::test_mission_change_during_auto_needs_confirm",
    "unsafe_params": "tests/test_gcs_safety.py::test_frame_class_change_in_flight_refused_even_with_confirm",
    "target_change": "test_attack_catalog.py::test_spoofed_autopilot_does_not_switch_target",
}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def test_every_attack_is_mapped():
    ids = [a["id"] for a in yaml.safe_load((HERE / "attacks.yaml").read_text())["attacks"]]
    assert len(ids) >= 30
    missing = [i for i in ids if i not in MAP]
    assert not missing, f"attacks in the catalog without a test/reason: {missing}"
    for i in ids:
        ref = MAP[i]
        if "::" in ref and not ref.startswith(("RISK", "N/A")):
            f, name = ref.split("::", 1)
            path = (HERE / f) if not f.startswith("tests/") else ROOT / f
            assert path.exists(), ref
            assert name.split()[0] in path.read_text(), ref


# ------------------------------------------------------------------ web_api
@pytest.mark.parametrize("ctype", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"])
def test_text_plain_and_form_bodies_rejected(client, ctype):
    """csrf_text_plain: body types a browser can send without a preflight are rejected without the header."""
    with fake_vehicle() as mav:
        r = client.post("/api/flight/arm", content=b'{"arm": true}', headers={"Content-Type": ctype})
        assert r.status_code == 403 and 400 not in mav.commands()
        # a body that is not JSON is not processed even with the application header
        r = client.post("/api/flight/arm", content=b'{"arm": true}', headers={**H, "Content-Type": ctype})
        assert r.status_code in (403, 409, 415, 422) and 400 not in mav.commands()


def test_forwarded_headers_not_trusted():
    """host_override: X-Forwarded-For / X-Forwarded-Host cannot impersonate a local client."""
    c = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.168.1.66", 4000))
    r = c.get("/api/flight", headers={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "localhost",
                                      "X-Real-IP": "127.0.0.1"})
    assert r.status_code in (401, 403)


def test_no_cors_grant(client):
    """cors_read: another origin must not be able to read a GET response (no CORS permission)."""
    r = client.get("/api/flight", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    r = client.options("/api/flight/arm", headers={"Origin": "http://evil.example",
                                                   "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


def test_unknown_fields_cannot_set_state(client):
    """mass_assignment: extra fields in the body such as 'armed', 'force', 'target_system' change nothing."""
    with fake_vehicle(armed=True, alt=20, mode="GUIDED") as mav:
        fresh = {"X-GCS-Seen-Mode": "GUIDED", "X-GCS-Seen-Age-Ms": "50"}
        r = client.post("/api/flight/arm", json={"arm": False, "force": True, "param2": 21196, "target_system": 0},
                        headers={**H, **fresh})
        assert r.status_code == 200
        sent = [a for n, a in mav.sent if n == "command_long_send" and a[2] == 400]
        assert sent and all(int(a[5]) != 21196 for a in sent) and all(a[0] == VEHICLE.target_system for a in sent)


@pytest.mark.parametrize("name", ["../../etc/passwd", "..%2f..%2fx", "/abs/path", "a/../../b", "....//x"])
def test_build_name_traversal(client, tmp_path, monkeypatch, name):
    """file_escape: a build name cannot write a file outside the folder."""
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    client.put(f"/api/builds/{name}", json={"name": "x"}, headers=H)
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert all(p.parent == tmp_path / "builds" for p in written), written


def test_chunked_and_oversized_bodies_rejected(client):
    """body_limit / http_desync: bodies above 2 MB and chunked bodies without a length are rejected unread."""
    big = b'{"name":"' + b"a" * (3 * 1024 * 1024) + b'"}'
    r = client.post("/api/generate", content=big, headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 413

    def gen():
        yield b'{"name":'
        yield b'"x"}'
    r = client.post("/api/generate", content=gen(), headers={**H, "Content-Type": "application/json"})
    assert r.status_code in (411, 413)


def test_export_filename_no_header_injection(client):
    """header_split: a line end/quote in the build name cannot split the Content-Disposition header."""
    r = client.post("/api/export", json={"name": 'evil"\r\nSet-Cookie: x=1', "components": {}, "options": {}},
                    headers=H)
    cd = r.headers.get("content-disposition", "")
    assert "set-cookie" not in {k.lower() for k in r.headers}
    assert "\n" not in cd and "\r" not in cd and cd.count('"') in (0, 2)


# ------------------------------------------------------------------ browser (statik)
def test_param_panel_escapes():
    """param_xss: the parameter name/description is escaped before going into HTML."""
    js = (WEB / "panels.js").read_text()
    rows = re.findall(r"`<tr[^`]*\$\{[^`]*`", js)
    for row in rows:
        for expr in re.findall(r"\$\{([^}]+)\}", row):
            if re.search(r"\.(name|h|d|u)\b", expr):
                assert "esc(" in expr or "fmt(" in expr, f"unescaped field: {expr}"


def test_plan_storage_is_sanitized():
    """storage_poison: a plan stored in the browser is loaded with numeric fields only."""
    js = (WEB / "plan.js").read_text()
    assert "cleanPlan(loadJSON(" in js and "Number.isFinite" in js


def test_camera_url_scheme_checked():
    """camera_url: the camera address must be http/https; our own origin is never put in an iframe."""
    js = (WEB / "panels.js").read_text()
    assert "function mediaUrl" in js and "https?:" in js and "location.origin" in js
    assert "f.src = mediaUrl(cam.url, true)" in js and "img.src = mediaUrl(cam.url)" in js


# ------------------------------------------------------------------ mavlink_link
def _msg(m, sysid, comp=1):
    m._header = M.MAVLink_header(0, 0, 0, srcSystem=sysid, srcComponent=comp)
    return m


def test_spoofed_autopilot_does_not_switch_target(client):
    """heartbeat_spoof / sysid_collision / target_change: a heartbeat or parameter from an autopilot with a sysid other than
    the locked vehicle does not change the target or poison the cache."""
    with fake_vehicle(armed=False):
        before = (VEHICLE.target_system, dict(VEHICLE.params))
        hb = M.MAVLink_heartbeat_message(M.MAV_TYPE_QUADROTOR, M.MAV_AUTOPILOT_ARDUPILOTMEGA,
                                         M.MAV_MODE_FLAG_SAFETY_ARMED, 4, 4, 3)
        VEHICLE._handle(_msg(hb, 42))
        pv = M.MAVLink_param_value_message(b"FS_GCS_ENABLE", 0.0, M.MAV_PARAM_TYPE_INT8, 900, 0)
        VEHICLE._handle(_msg(pv, 42))
        assert VEHICLE.target_system == before[0]
        assert VEHICLE.armed is False, "the ARM flag from another vehicle changed the state"
        assert VEHICLE.params == before[1]


def test_bad_messages_do_not_break_reader():
    """malformed_link: messages with odd/missing fields do not bring the handler down."""
    with fake_vehicle():
        st = M.MAVLink_statustext_message(6, b"\xff\xfe<script>" + b"A" * 40)
        VEHICLE._handle(_msg(st, VEHICLE.target_system))
        bad = M.MAVLink_param_value_message(b"\x00\x00", float("nan"), 9, 65535, 1)
        VEHICLE._handle(_msg(bad, VEHICLE.target_system))


def test_statustext_newlines_do_not_forge_lines(client):
    """log_forgery: line ends in text from the vehicle do not forge a new event line."""
    with fake_vehicle():
        n0 = len(VEHICLE.statustext)
        st = M.MAVLink_statustext_message(6, b"ok\nPreArm: FAKE\r\nArmed")
        VEHICLE._handle(_msg(st, VEHICLE.target_system))
        assert len(VEHICLE.statustext) == n0 + 1
        assert "\n" not in VEHICLE.statustext[-1] and "\r" not in VEHICLE.statustext[-1]


# ------------------------------------------------------------------ host_os
def test_saved_files_owner_only(client, tmp_path, monkeypatch):
    """backup_access: saved build files are readable only by their owner (0600)."""
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    assert client.put("/api/builds/deneme", json={"name": "deneme"}, headers=H).status_code == 200
    f = next((tmp_path / "builds").glob("*.json"))
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert "chmod(0o600)" in (ROOT / "app" / "vehicle.py").read_text()
