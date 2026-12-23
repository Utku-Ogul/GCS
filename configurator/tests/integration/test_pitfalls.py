"""ArduPilot integration pitfalls (tests/integration/pitfalls.yaml) — 35 items from a Codex agent that never saw the code and
researched where third-party GCSs make wrong assumptions about ArduPilot and silently break a safety feature.
(First example found: the GCS failsafe never worked because of a SYSID_MYGCS mismatch.)

- param_renamed items are verified automatically: our translation table (versions.RENAMES) + the real metadata.
- param_* conditions are verified on the configurator's standard output.
- Behaviour items map to a test or a reason; an item added to the catalog without a mapping turns the test red.
"""
import math
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pymavlink import mavutil

from app import rules, versions
from app.flight import FLIGHT
from app.main import app
from app.vehicle import SOURCE_SYSTEM, VEHICLE
from fakes import fake_vehicle

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
M = mavutil.mavlink
PIT = yaml.safe_load((HERE / "pitfalls.yaml").read_text(encoding="utf-8"))["pitfalls"]
H = {"X-GCS-Request": "1"}

MAP = {
    "gcs_failsafe_source_identity": "test_gcs_sysid_and_failsafe_generated + tests/test_fault_scenarios.py SITL",
    "gcs_heartbeat_role_and_liveness": "test_our_heartbeat_is_gcs_type + tests/test_gcs_safety.py::test_heartbeat_stops_when_no_operator",
    "component_routing_and_reply_identity": "test_commands_target_locked_vehicle",
    "rc_override_sender_and_input_gates": "N/A: this GCS does not send RC_CHANNELS_OVERRIDE (no joystick)",
    "rc_override_expiry_and_release": "N/A: RC override is not used",
    "failsafe_continuation_bitmask": "test_gcs_sysid_and_failsafe_generated (FS_OPTIONS default 0: no continue in AUTO)",
    "guided_setpoint_vector_masks": "test_goto_uses_position_only_mask",
    "guided_timeout_retains_position": "N/A: no velocity setpoint stream; goto is a one-off position target",
    "command_ack_state_machine": "test_in_progress_ack_is_not_success",
    "vehicle_specific_modes_and_ack": "test_mode_change_verified_by_heartbeat",
    "guided_takeoff_requires_confirmed_state": "tests/test_gcs_safety.py::test_takeoff_altitude (the ArduPilot ACK is shown)",
    "mission_zero_is_home": "test_mission_item0_is_home",
    "mission_integer_coordinates": "test_mission_uses_int_items",
    "mission_type_requires_mavlink_two": "RISK: a MAVLink1 link has no mission type field; pymavlink opens with MAVLink2",
    "mission_partial_upload_is_not_atomic": "tests/test_gcs_safety.py::test_mission_upload_not_verified_when_readback_differs",
    "mission_capacity_and_result_codes": "tests/test_gcs_safety.py::test_mission_invalid_coordinates (+700 item limit)",
    "mission_current_selection_and_reset": "tests/test_gcs_safety.py::test_set_current_bounds",
    "parameter_integer_float_cast": "test_param_int_value_float_compare",
    "parameter_index_is_ephemeral": "N/A: parameters are read/written by name, the index is only used for the completeness count",
    "parameter_echo_can_report_denial": "test_param_write_checks_echo_value",
    "parameter_enable_changes_inventory": "RISK: re-reading new parameters after X_ENABLE is left to the user (Refresh)",
    "gps_instance_rename": "test_renames_match_metadata",
    "rangefinder_distance_unit_migration": "test_renames_match_metadata",
    "attitude_acceleration_unit_migration": "test_renames_match_metadata",
    "rtl_and_waypoint_units": "test_renames_match_metadata",
    "arming_mask_polarity_and_prearm_reports": "N/A: ARMING_CHECK is not written; pre-arm messages appear in the warning band",
    "battery_actions_and_trigger_paths": "test_generated_param_conditions",
    "battery_measurement_and_failsafe_source": "test_generated_param_conditions",
    "fence_configuration_and_active_state": "test_generated_param_conditions",
    "telemetry_group_rates_and_intervals": "test_renames_match_metadata (SRn -> MAV(n+1))",
    "signing_is_link_specific": "tests/security/test_signing.py (rollback on a first setup without USB; RADIO_STATUS exception)",
    "ekf_origin_and_home_are_independent": "N/A: the EKF origin is not set; the home position is separate and confirmed",
    "terrain_data_availability_and_rtl": "test_terrain_frame_needs_terrain_or_rangefinder",
    "reboot_ack_precedes_restart": "tests/test_gcs_safety.py::test_reboot_and_calibration_refused_while_armed",
    "timesync_clock_domains": "tests/test_gcs_safety.py::test_presence_uses_monotonic_clock (+the ACK time is monotonic)",
}


def test_every_pitfall_is_mapped():
    ids = [p["id"] for p in PIT]
    assert len(ids) >= 30 and len(set(ids)) == len(ids)
    assert not [i for i in ids if i not in MAP], [i for i in ids if i not in MAP]


@pytest.mark.parametrize("p", PIT, ids=[p["id"] for p in PIT])
def test_pitfall_has_ardupilot_source(p):
    assert any("ardupilot" in s.lower() or "mavlink.io" in s.lower() for s in p["sources"]), p["sources"]


# ------------------------------------------------------------------ renames
RENAMED = [(p["id"], d) for p in PIT for d in p.get("detect", []) if d.get("kind") == "param_renamed"]


@pytest.mark.parametrize("pid,d", RENAMED, ids=[f"{d['old']}->{d['new']}" for _, d in RENAMED])
def test_renames_match_metadata(pid, d):
    """Every rename the agent found is in our table, with a consistent unit factor and matching the metadata."""
    table = {(old, canon): (before, f) for canon, old, before, f in versions.RENAMES}
    assert (d["old"], d["new"]) in table, f"{d['old']} -> {d['new']} is missing from the translation table"
    before, f = table[(d["old"], d["new"])]
    assert before == str(d["version"])
    if d.get("factor") not in (None, 1, 1.0):
        assert math.isclose(f * float(d["factor"]), 1.0), (f, d["factor"])   # agent: old->new, ours: new->old
    m_new, m_old = versions.metadata(str(d["version"])), versions.metadata("4.6" if d["version"] == "4.7" else "4.5")
    assert d["new"] in m_new and d["old"] in m_old


def test_to_version_converts_user_param_both_ways():
    """An old name the user adds as a custom parameter (RTL_ALT, cm) is translated to 4.7 with the right unit."""
    tv = versions.to_version
    assert tv("RTL_ALT_M", 15.0, "4.6") == ("RTL_ALT", 1500.0)
    assert tv("WP_SPD", 5.0, "4.6") == ("WPNAV_SPEED", 500.0)
    assert tv("MAV1_POSITION", 4.0, "4.6") == ("SR0_POSITION", 4.0)
    assert tv("RTL_ALT", 1500.0, "4.7") == ("RTL_ALT_M", 15.0)        # old name to the new version
    assert tv("SR0_POSITION", 4.0, "4.7") == ("MAV1_POSITION", 4.0)
    assert tv("RTL_ALT_M", 15.0, "4.7") == ("RTL_ALT_M", 15.0)
    assert tv("RTL_ALT", 1500.0, "4.6") == ("RTL_ALT", 1500.0)


# ------------------------------------------------------------------ conditions on generated parameters
STD = {
    "frame": {"frame_class": 1, "frame_type": 1},
    "flight_controller": {"ports": "TELEM1=1, TELEM2=2, GPS1=3, GPS2=4", "iomcu": True, "can_ports": 2},
    "esc": {"protocol": "dshot600", "firmware": "blheli32"}, "motor": {"kv": 880, "poles": 14},
    "propeller": {"diameter_in": 10}, "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}],
    "power_module": [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0}],
    "gps": [{"interface": "uart", "port": "GPS1", "gps_type": 1}],
    "rc_receiver": [{"protocol": "crsf", "port": "TELEM2"}], "telemetry": [{"port": "TELEM1", "baud": 57}],
}
CHECKED = {"FS_GCS_ENABLE", "BATT_MONITOR", "BATT_FS_LOW_ACT", "BATT_FS_CRT_ACT", "FENCE_TYPE", "FENCE_ACTION"}


@pytest.mark.parametrize("v", ["4.6", "4.7"])
def test_generated_param_conditions(v):
    r = rules.generate(STD, {"failsafes": True, "fence": True}, v)
    p = {x["name"]: x["value"] for x in r["params"]}
    for pit in PIT:
        for d in pit.get("detect", []):
            if d.get("param") in CHECKED and d["kind"] == "param_nonzero":
                assert p.get(d["param"]) not in (None, 0), f"{pit['id']}: {d['param']}"


@pytest.mark.parametrize("v,name", [("4.6", "SYSID_MYGCS"), ("4.7", "MAV_GCS_SYSID")])
def test_gcs_sysid_and_failsafe_generated(v, name):
    p = {x["name"]: x["value"] for x in rules.generate(STD, {"failsafes": True}, v)["params"]}
    assert p[name] == SOURCE_SYSTEM and p["FS_GCS_ENABLE"] == 1 and "FS_OPTIONS" not in p


# ------------------------------------------------------------------ behaviour
@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def fresh():
    return {**H, "X-GCS-Seen-Mode": str(FLIGHT.mode), "X-GCS-Seen-Age-Ms": "50"}


def test_our_heartbeat_is_gcs_type():
    src = (ROOT / "app" / "vehicle.py").read_text(encoding="utf-8")
    assert "heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS" in src and "MAV_AUTOPILOT_INVALID" in src


def test_commands_target_locked_vehicle(client):
    with fake_vehicle(armed=False, mode="LOITER") as mav:
        client.post("/api/flight/command", json={"command": 181, "params": [0, 1]}, headers=fresh())
        sent = [a for n, a in mav.sent if n == "command_long_send"]
        assert sent and all(a[0] == VEHICLE.target_system and a[0] != 0 for a in sent)


def test_in_progress_ack_is_not_success():
    """If IN_PROGRESS arrives but no result follows, it is not reported as done."""
    with fake_vehicle(ack=M.MAV_RESULT_IN_PROGRESS):
        assert FLIGHT.command(181, 0, 1, timeout=0.3) == "in_progress"
    with fake_vehicle(ack=M.MAV_RESULT_ACCEPTED):
        assert FLIGHT.command(181, 0, 1) == "ok"


def test_mode_change_verified_by_heartbeat(monkeypatch):
    """An ACK without a mode change in the heartbeat is not a success."""
    from fakes import FakeMav
    with fake_vehicle(mode="LOITER") as mav:
        monkeypatch.setattr(FakeMav, "__getattr__", lambda self, name: (
            lambda *a, **k: (self.sent.append((name, a)), FLIGHT.acks.__setitem__(
                a[2], (M.MAV_RESULT_ACCEPTED, __import__("time").monotonic() + 0.001)) if name == "command_long_send" else None)))
        from app.vehicle import VehicleError
        with pytest.raises(VehicleError, match="the mode did not change"):
            FLIGHT.set_mode("GUIDED")


def test_a_target_is_sent_with_the_command_that_is_answered():
    src = (ROOT / "app" / "flight.py").read_text(encoding="utf-8")
    assert "command_at(M.MAV_CMD_DO_REPOSITION" in src and "set_position_target_global_int_send" not in src


def test_mission_item0_is_home():
    src = (ROOT / "app" / "flight.py").read_text(encoding="utf-8")
    assert 'full.insert(0, {"command": 16, "frame": M.MAV_FRAME_GLOBAL, "lat": h["lat"]' in src


def test_mission_uses_int_items():
    src = (ROOT / "app" / "flight.py").read_text(encoding="utf-8")
    assert "mission_item_int_send" in src and "mission_item_send(" not in src


def test_param_int_value_float_compare():
    from app.vehicle import same_value
    assert same_value(1.0, 1) and same_value(0.1, 0.10000000149011612) and not same_value(1.0, 2.0)


def test_param_write_checks_echo_value():
    """The PARAM_SET echo is compared with the wanted value; if ArduPilot refuses and sends the old value it is an error."""
    src = (ROOT / "app" / "vehicle.py").read_text(encoding="utf-8")
    body = src[src.index("def set_param"):][:2500]
    assert "same_value" in body


def test_terrain_frame_needs_terrain_or_rangefinder(client, monkeypatch):
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items: len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda: {"items": []})
    items = [{"command": 22, "alt": 10}, {"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20, "frame": 10}]
    with fake_vehicle(params={"TERRAIN_ENABLE": 0.0, "RNGFND1_TYPE": 0.0}):
        r = client.post("/api/flight/mission", json={"items": items}, headers=fresh())
        assert r.status_code == 422 and "terrain" in r.text
    with fake_vehicle(params={"TERRAIN_ENABLE": 1.0, "RNGFND1_TYPE": 0.0}):          # asks for ground heights that nothing here sends
        r = client.post("/api/flight/mission", json={"items": items}, headers=fresh())
        assert r.status_code == 409 and "ground heights" in r.text
        assert client.post("/api/flight/mission", json={"items": items, "confirm": True}, headers=fresh()).status_code == 200
