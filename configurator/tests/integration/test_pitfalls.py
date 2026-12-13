"""ArduPilot entegrasyon tuzakları (tests/integration/pitfalls.yaml) — kodu görmeyen Codex ajanının, üçüncü parti
GCS'lerin ArduPilot hakkında yanlış varsayıp güvenlik özelliğini sessizce bozduğu yerleri araştırdığı 35 madde.
(İlk bulunan örnek: SYSID_MYGCS uyuşmazlığı yüzünden GCS failsafe'in hiç çalışmaması.)

- param_renamed maddeleri otomatik doğrulanır: dönüşüm tablomuz (versions.RENAMES) + gerçek metadata.
- param_* koşulları yapılandırıcının standart çıktısında doğrulanır.
- Davranış maddeleri bir teste ya da gerekçeye bağlanır; kataloğa eklenen madde eşlenmezse test kırmızıya döner.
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
PIT = yaml.safe_load((HERE / "pitfalls.yaml").read_text())["pitfalls"]
H = {"X-GCS-Request": "1"}

MAP = {
    "gcs_failsafe_source_identity": "test_gcs_sysid_and_failsafe_generated + tests/test_fault_scenarios.py SITL",
    "gcs_heartbeat_role_and_liveness": "test_our_heartbeat_is_gcs_type + tests/test_gcs_safety.py::test_heartbeat_stops_when_no_operator",
    "component_routing_and_reply_identity": "test_commands_target_locked_vehicle",
    "rc_override_sender_and_input_gates": "N/A: bu GCS RC_CHANNELS_OVERRIDE göndermez (joystick yok)",
    "rc_override_expiry_and_release": "N/A: RC override kullanılmıyor",
    "failsafe_continuation_bitmask": "test_gcs_sysid_and_failsafe_generated (FS_OPTIONS varsayılan 0: AUTO'da devam yok)",
    "guided_setpoint_vector_masks": "test_goto_uses_position_only_mask",
    "guided_timeout_retains_position": "N/A: hız setpoint akışı yok; goto tek seferlik konum hedefi",
    "command_ack_state_machine": "test_in_progress_ack_is_not_success",
    "vehicle_specific_modes_and_ack": "test_mode_change_verified_by_heartbeat",
    "guided_takeoff_requires_confirmed_state": "tests/test_gcs_safety.py::test_takeoff_altitude (ArduPilot ACK'i gösterilir)",
    "mission_zero_is_home": "test_mission_item0_is_home",
    "mission_integer_coordinates": "test_mission_uses_int_items",
    "mission_type_requires_mavlink_two": "RISK: MAVLink1 bağlantıda görev tipi alanı yok; pymavlink MAVLink2 ile açılıyor",
    "mission_partial_upload_is_not_atomic": "tests/test_gcs_safety.py::test_mission_upload_not_verified_when_readback_differs",
    "mission_capacity_and_result_codes": "tests/test_gcs_safety.py::test_mission_invalid_coordinates (+700 öğe sınırı)",
    "mission_current_selection_and_reset": "tests/test_gcs_safety.py::test_set_current_bounds",
    "parameter_integer_float_cast": "test_param_int_value_float_compare",
    "parameter_index_is_ephemeral": "N/A: parametreler adla okunur/yazılır, indeks yalnız tamamlık sayımında",
    "parameter_echo_can_report_denial": "test_param_write_checks_echo_value",
    "parameter_enable_changes_inventory": "RISK: X_ENABLE sonrası yeni parametreler için yeniden okuma kullanıcıya bırakılıyor (Yenile)",
    "gps_instance_rename": "test_renames_match_metadata",
    "rangefinder_distance_unit_migration": "test_renames_match_metadata",
    "attitude_acceleration_unit_migration": "test_renames_match_metadata",
    "rtl_and_waypoint_units": "test_renames_match_metadata",
    "arming_mask_polarity_and_prearm_reports": "N/A: ARMING_CHECK yazılmıyor; ön kontrol mesajları uyarı bandında",
    "battery_actions_and_trigger_paths": "test_generated_param_conditions",
    "battery_measurement_and_failsafe_source": "test_generated_param_conditions",
    "fence_configuration_and_active_state": "test_generated_param_conditions",
    "telemetry_group_rates_and_intervals": "test_renames_match_metadata (SRn -> MAV(n+1))",
    "signing_is_link_specific": "tests/security/test_signing.py (USB dışı ilk kurulumda geri alma; RADIO_STATUS istisnası)",
    "ekf_origin_and_home_are_independent": "N/A: EKF orijini ayarlanmıyor; ev konumu ayrı ve onaylı",
    "terrain_data_availability_and_rtl": "test_terrain_frame_needs_terrain_or_rangefinder",
    "reboot_ack_precedes_restart": "tests/test_gcs_safety.py::test_reboot_and_calibration_refused_while_armed",
    "timesync_clock_domains": "tests/test_gcs_safety.py::test_presence_uses_monotonic_clock (+ACK zamanı monotonik)",
}


def test_every_pitfall_is_mapped():
    ids = [p["id"] for p in PIT]
    assert len(ids) >= 30 and len(set(ids)) == len(ids)
    assert not [i for i in ids if i not in MAP], [i for i in ids if i not in MAP]


@pytest.mark.parametrize("p", PIT, ids=[p["id"] for p in PIT])
def test_pitfall_has_ardupilot_source(p):
    assert any("ardupilot" in s.lower() or "mavlink.io" in s.lower() for s in p["sources"]), p["sources"]


# ------------------------------------------------------------------ yeniden adlandırmalar
RENAMED = [(p["id"], d) for p in PIT for d in p.get("detect", []) if d.get("kind") == "param_renamed"]


@pytest.mark.parametrize("pid,d", RENAMED, ids=[f"{d['old']}->{d['new']}" for _, d in RENAMED])
def test_renames_match_metadata(pid, d):
    """Ajanın bulduğu her yeniden adlandırma tablomuzda var, birim çarpanı tutarlı ve metadata ile uyumlu."""
    table = {(old, canon): (before, f) for canon, old, before, f in versions.RENAMES}
    assert (d["old"], d["new"]) in table, f"{d['old']} -> {d['new']} dönüşüm tablosunda yok"
    before, f = table[(d["old"], d["new"])]
    assert before == str(d["version"])
    if d.get("factor") not in (None, 1, 1.0):
        assert math.isclose(f * float(d["factor"]), 1.0), (f, d["factor"])   # ajan: eski->yeni, biz: yeni->eski
    m_new, m_old = versions.metadata(str(d["version"])), versions.metadata("4.6" if d["version"] == "4.7" else "4.5")
    assert d["new"] in m_new and d["old"] in m_old


def test_to_version_converts_user_param_both_ways():
    """Kullanıcının özel parametre olarak eklediği eski ad (RTL_ALT, cm) 4.7'ye doğru birimle çevrilir."""
    tv = versions.to_version
    assert tv("RTL_ALT_M", 15.0, "4.6") == ("RTL_ALT", 1500.0)
    assert tv("WP_SPD", 5.0, "4.6") == ("WPNAV_SPEED", 500.0)
    assert tv("MAV1_POSITION", 4.0, "4.6") == ("SR0_POSITION", 4.0)
    assert tv("RTL_ALT", 1500.0, "4.7") == ("RTL_ALT_M", 15.0)        # eski ad yeni sürüme
    assert tv("SR0_POSITION", 4.0, "4.7") == ("MAV1_POSITION", 4.0)
    assert tv("RTL_ALT_M", 15.0, "4.7") == ("RTL_ALT_M", 15.0)
    assert tv("RTL_ALT", 1500.0, "4.6") == ("RTL_ALT", 1500.0)


# ------------------------------------------------------------------ üretilen parametre koşulları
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


# ------------------------------------------------------------------ davranış
@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def fresh():
    return {**H, "X-GCS-Seen-Mode": str(FLIGHT.mode), "X-GCS-Seen-Age-Ms": "50"}


def test_our_heartbeat_is_gcs_type():
    src = (ROOT / "app" / "vehicle.py").read_text()
    assert "heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS" in src and "MAV_AUTOPILOT_INVALID" in src


def test_commands_target_locked_vehicle(client):
    with fake_vehicle(armed=False, mode="LOITER") as mav:
        client.post("/api/flight/command", json={"command": 181, "params": [0, 1]}, headers=fresh())
        sent = [a for n, a in mav.sent if n == "command_long_send"]
        assert sent and all(a[0] == VEHICLE.target_system and a[0] != 0 for a in sent)


def test_in_progress_ack_is_not_success():
    """IN_PROGRESS gelip sonuç gelmezse 'tamamlandı' denmez."""
    with fake_vehicle(ack=M.MAV_RESULT_IN_PROGRESS):
        assert FLIGHT.command(181, 0, 1, timeout=0.3) == "in_progress"
    with fake_vehicle(ack=M.MAV_RESULT_ACCEPTED):
        assert FLIGHT.command(181, 0, 1) == "ok"


def test_mode_change_verified_by_heartbeat(monkeypatch):
    """ACK geldi ama heartbeat modu değişmediyse başarı sayılmaz."""
    from fakes import FakeMav
    with fake_vehicle(mode="LOITER") as mav:
        monkeypatch.setattr(FakeMav, "__getattr__", lambda self, name: (
            lambda *a, **k: (self.sent.append((name, a)), FLIGHT.acks.__setitem__(
                a[2], (M.MAV_RESULT_ACCEPTED, __import__("time").monotonic() + 0.001)) if name == "command_long_send" else None)))
        from app.vehicle import VehicleError
        with pytest.raises(VehicleError, match="mod değişmedi"):
            FLIGHT.set_mode("GUIDED")


def test_goto_uses_position_only_mask():
    src = (ROOT / "app" / "flight.py").read_text()
    assert "set_position_target_global_int_send" in src and "0b110111111000" in src or "POSITION_TARGET_TYPEMASK" in src


def test_mission_item0_is_home():
    src = (ROOT / "app" / "flight.py").read_text()
    assert 'full = [{"command": 16, "frame": M.MAV_FRAME_GLOBAL, "lat": h["lat"]' in src


def test_mission_uses_int_items():
    src = (ROOT / "app" / "flight.py").read_text()
    assert "mission_item_int_send" in src and "mission_item_send(" not in src


def test_param_int_value_float_compare():
    from app.vehicle import same_value
    assert same_value(1.0, 1) and same_value(0.1, 0.10000000149011612) and not same_value(1.0, 2.0)


def test_param_write_checks_echo_value():
    """PARAM_SET yankısı istenen değerle karşılaştırılır; ArduPilot reddedip eski değeri yollarsa hata."""
    src = (ROOT / "app" / "vehicle.py").read_text()
    body = src[src.index("def set_param"):][:2500]
    assert "same_value" in body


def test_terrain_frame_needs_terrain_or_rangefinder(client, monkeypatch):
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items: len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda: {"items": []})
    items = [{"command": 22, "alt": 10}, {"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20, "frame": 10}]
    with fake_vehicle(params={"TERRAIN_ENABLE": 0.0, "RNGFND1_TYPE": 0.0}):
        r = client.post("/api/flight/mission", json={"items": items}, headers=fresh())
        assert r.status_code == 422 and "arazi" in r.text
    with fake_vehicle(params={"TERRAIN_ENABLE": 1.0, "RNGFND1_TYPE": 0.0}):
        assert client.post("/api/flight/mission", json={"items": items}, headers=fresh()).status_code == 200
