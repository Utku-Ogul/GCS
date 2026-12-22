"""Rule engine tests (v2). Run: configurator/.venv/bin/pytest configurator/tests"""
import copy
import math

import pytest

from app import catalog, paramfile, rules, versions

VERSIONS = ["4.5", "4.6", "4.7"]

BASE = {
    "frame": {"frame_class": 1, "frame_type": 1},
    "flight_controller": {"ports": "TELEM1=1, TELEM2=2, GPS1=3, GPS2=4, TELEM3=5", "iomcu": True, "can_ports": 2},
    "esc": {"protocol": "dshot600", "firmware": "blheli32"},
    "motor": {"kv": 880, "poles": 14},
    "propeller": {"diameter_in": 10},
    "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}],
    "power_module": [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0}],
    "gps": [{"interface": "uart", "port": "GPS1", "gps_type": 1}],
}


def build(**over):
    c = copy.deepcopy(BASE)
    c.update(copy.deepcopy(over))
    return c


def params(result):
    return {p["name"]: p["value"] for p in result["params"]}


def gen(c, opts=None, v="4.7"):
    return rules.generate(c, opts or {}, v)


# ------------------------------------------------------------- formulas
def test_battery_voltages_match_mission_planner_defaults():
    p = params(gen(build()))
    assert p["BATT_ARM_VOLT"] == pytest.approx(14.7)
    assert p["BATT_LOW_VOLT"] == pytest.approx(14.4)
    assert p["BATT_CRT_VOLT"] == pytest.approx(14.0)
    assert p["MOT_BAT_VOLT_MAX"] == pytest.approx(16.8)
    assert p["MOT_BAT_VOLT_MIN"] == pytest.approx(13.2)


def test_initial_tune_9inch():
    p = params(gen(build(propeller={"diameter_in": 9}), {"initial_tune": True}, "4.5"))
    assert p["INS_GYRO_FILTER"] == 44            # 400 / 9
    assert p["ATC_ACCEL_Y_MAX"] == 27900         # MP: (360 - 9·9) deg/s/s × 100
    assert p["ATC_RAT_PIT_FLTD"] == 22


@pytest.mark.parametrize("d,gyro,acc_p,expo", [(5, 80, None, 0.55), (10, 40, 1100, 0.65), (20, 20, 500, 0.75),
                                                (30, 20, 200, 0.75)])
def test_initial_tune_wiki_anchors(d, gyro, acc_p, expo):
    """The table points of the ArduPilot wiki 'Setting up for Tuning' must match exactly."""
    p = params(gen(build(propeller={"diameter_in": d}), {"initial_tune": True}, "4.7"))
    assert p["INS_GYRO_FILTER"] == gyro
    assert p["MOT_THST_EXPO"] == pytest.approx(expo)
    if acc_p:
        assert p["ATC_ACC_P_MAX"] == acc_p


@pytest.mark.parametrize("v,name,factor", [("4.5", "ATC_ACCEL_P_MAX", 100), ("4.6", "ATC_ACCEL_P_MAX", 100),
                                           ("4.7", "ATC_ACC_P_MAX", 1)])
def test_accel_rename(v, name, factor):
    p = params(gen(build(), {"initial_tune": True}, v))
    assert name in p
    assert p[name] / factor == pytest.approx(params(gen(build(), {"initial_tune": True}))["ATC_ACC_P_MAX"])


def test_all_renames_exist_in_metadata():
    for canon, _old, _before, _f in versions.RENAMES:
        for v in VERSIONS:
            name, _ = versions.to_version(canon, 1, v)
            assert name in versions.metadata(v, "plane" if canon.startswith("Q_") else "copter"), (v, canon, name)


# ------------------------------------------------------------- GPS
def test_gps_field_params_and_rename():
    g = {"interface": "uart", "port": "GPS1", "gps_type": 2, "rate_ms": 100, "gnss_mode": 71, "pos_x": 0.1}
    p47 = params(gen(build(gps=[g])))
    p45 = params(gen(build(gps=[g]), v="4.5"))
    assert p47["GPS1_TYPE"] == 2 and p47["GPS1_RATE_MS"] == 100 and p47["GPS1_GNSS_MODE"] == 71
    assert p45["GPS_TYPE"] == 2 and p45["GPS_RATE_MS"] == 100 and p45["GPS_POS1_X"] == pytest.approx(0.1)
    assert p47["SERIAL3_PROTOCOL"] == 5


def test_dronecan_gps_enables_can():
    g = {"interface": "dronecan", "gps_type": 9, "can_port": 2}
    p = params(gen(build(gps=[g])))
    assert p["CAN_P2_DRIVER"] == 1 and p["CAN_D1_PROTOCOL"] == 1 and p["GPS1_TYPE"] == 9


def test_dronecan_gps_without_can_port_is_error():
    fc = dict(BASE["flight_controller"], can_ports=0)
    r = gen(build(flight_controller=fc, gps=[{"interface": "dronecan", "gps_type": 9}]))
    assert any("CAN" in e for e in r["errors"])


def test_dronecan_type_on_uart_is_error():
    r = gen(build(gps=[{"interface": "uart", "port": "GPS1", "gps_type": 9}]))
    assert r["errors"]


def test_moving_baseline_pair():
    gps = [{"interface": "uart", "port": "GPS1", "gps_type": 17, "pos_x": 0.25, "pos_y": 0},
           {"interface": "uart", "port": "GPS2", "gps_type": 18, "pos_x": -0.25, "pos_y": 0}]
    r = gen(build(gps=gps), {"gps_auto_switch": 1})
    assert not r["errors"], r["errors"]
    p = params(r)
    assert p["GPS1_TYPE"] == 17 and p["GPS2_TYPE"] == 18 and p["EK3_SRC1_YAW"] in (2, 3)
    assert p["GPS_AUTO_SWITCH"] == 1


def test_moving_baseline_needs_both_roles_and_positions():
    assert gen(build(gps=[{"interface": "uart", "port": "GPS1", "gps_type": 18, "pos_x": 0, "pos_y": 0}]))["errors"]
    assert gen(build(gps=[{"interface": "uart", "port": "GPS1", "gps_type": 17},
                          {"interface": "uart", "port": "GPS2", "gps_type": 18}]))["errors"]


# ------------------------------------------------------------- port / required fields
def test_port_collision_is_error():
    r = gen(build(rc_receiver={"protocol": "crsf", "port": "GPS1"}))
    assert any("already used" in e for e in r["errors"])


def test_unknown_port_is_error():
    r = gen(build(telemetry=[{"port": "TELEM9", "protocol": 2, "baud": 57}]))
    assert any("TELEM9" in e for e in r["errors"])


def test_missing_required_component():
    c = build()
    del c["motor"]
    assert any("Motor" in e for e in gen(c)["errors"])


def test_required_field_must_be_entered():
    r = gen(build(motor={"kv": 880}))   # the pole count has a default; KV is required
    assert not r["errors"]
    r = gen(build(propeller={"diameter_in": None}))
    assert any("is required" in e for e in r["errors"])


def test_elrs_sets_bits_on_default():
    p = params(gen(build(rc_receiver={"protocol": "elrs", "port": "TELEM2", "elrs_420k": True})))
    assert p["RC_OPTIONS"] == 32 | (1 << 9) | (1 << 13)
    assert p["SERIAL2_PROTOCOL"] == 23


# ------------------------------------------------------------- multiple batteries, ESC
def test_second_battery_uses_batt2():
    bats = BASE["battery"] + [{"chemistry": "liion", "cells": 6, "capacity_mah": 8400}]
    pms = BASE["power_module"] + [{"monitor": 21}]
    p = params(gen(build(battery=bats, power_module=pms)))
    assert p["BATT2_MONITOR"] == 21 and p["BATT2_CAPACITY"] == 8400
    assert p["BATT2_LOW_VOLT"] == pytest.approx(6 * 3.1)


def test_bidir_dshot_reverse_and_output_offset():
    esc = {"protocol": "dshot600", "firmware": "blheli32", "bidir": True, "reversed": "1, 3"}
    p = params(gen(build(esc=esc, frame={"frame_class": 1, "frame_type": 1, "motor_output_start": 9})))
    assert p["SERVO9_FUNCTION"] == 33 and p["SERVO12_FUNCTION"] == 36
    assert p["SERVO_BLH_BDMASK"] == 0xF00
    assert p["SERVO_BLH_RVMASK"] == (1 << 8) | (1 << 10)
    assert p["INS_HNTCH_MODE"] == 3 and p["SERVO_BLH_POLES"] == 14


# ------------------------------------------------------------- custom parameters
def test_override_beats_rules_and_fields():
    g = dict(BASE["gps"][0], rate_ms=200, _overrides="GPS1_RATE_MS=100\nGPS_SAVE_CFG = 0")
    r = gen(build(gps=[g]))
    p = params(r)
    assert p["GPS1_RATE_MS"] == 100 and p["GPS_SAVE_CFG"] == 0
    assert any(x["override"] for x in r["params"] if x["name"] == "GPS_SAVE_CFG")
    assert any("overrode" in n for n in r["notes"])


def test_bad_override_line_is_error():
    r = gen(build(motor={"kv": 880, "_overrides": "this is an error"}))
    assert any("not understood" in e for e in r["errors"])


def test_override_renamed_for_old_version():
    r = gen(build(gps=[dict(BASE["gps"][0], _overrides="GPS1_DELAY_MS=50")]), v="4.5")
    assert params(r)["GPS_DELAY_MS"] == 50


# ------------------------------------------------------------- custom frame
def _custom(motors):
    return {"frame_class": 15, "custom_name": "test", "motors": motors}


def test_custom_frame_lua_matches_quad_x():
    # The factors generated from the standard Quad X angles must equal AP_MotorsMatrix add_motor()
    motors = [{"angle": 45, "dir": "ccw"}, {"angle": -135, "dir": "ccw"},
              {"angle": -45, "dir": "cw"}, {"angle": 135, "dir": "cw"}]
    r = gen(build(frame=_custom(motors)))
    assert not r["errors"], r["errors"]
    assert params(r)["SCR_ENABLE"] == 1 and params(r)["FRAME_CLASS"] == 15
    lua = r["files"][0]["content"]
    for i, m in enumerate(motors):
        a = math.radians(m["angle"])
        roll, pitch = round(math.cos(a + math.pi / 2), 4) + 0.0, round(math.cos(a), 4) + 0.0
        yaw = 1 if m["dir"] == "ccw" else -1
        assert f"add_motor_raw({i}, {roll:g}, {pitch:g}, {yaw}, {i + 1})" in lua
    assert "MotorsMatrix:init(4)" in lua


def test_custom_frame_needs_three_motors():
    assert gen(build(frame=_custom([{"angle": 0, "dir": "cw"}, {"angle": 180, "dir": "ccw"}])))["errors"]


# ------------------------------------------------------------- catalog integrity
@pytest.mark.parametrize("v", VERSIONS)
def test_every_preset_produces_only_known_params(v):
    """With every template fitted on its own to the base build, the generated parameters must exist in that version."""
    for cat in catalog.load_catalog()["categories"]:
        for p in cat["presets"]:
            values = dict(p["values"])
            for f in cat["fields"]:     # test value for required/missing values that the template lacks
                if values.get(f["id"]) is None and (f.get("required") or f["id"] in p.get("need_input", [])):
                    values[f["id"]] = {"number": max(1, f.get("min", 1)), "port": "TELEM3"}.get(f["type"], f.get("default"))
            if values.get("port") is None and any(f["type"] == "port" for f in cat["fields"]):
                values["port"] = "TELEM3"
            c = build(**{cat["id"]: [values] if cat["max_instances"] > 1 else values})
            if cat["id"] == "flight_controller":
                c["gps"] = [{"interface": "builtin", "gps_type": 1}]
            r = gen(c, {"initial_tune": True, "failsafes": True}, v)
            unknown = [x["name"] for x in r["params"] if not x["known"]]
            assert not unknown, f"{cat['id']}/{p['id']} @ {v}: {unknown}"
            ignorable = ("is used by both", "select a serial port", "already used", "is not defined on the flight controller", "is required", "is needed", "pin", "supports up to", "CAN", "ESC telemetry", "min distance", "moving baseline", "antenna position")
            hard = [e for e in r["errors"] if not any(k in e for k in ignorable)]
            assert not hard, f"{cat['id']}/{p['id']} @ {v}: {hard}"


def test_presets_use_only_known_fields_and_values():
    for cat in catalog.load_catalog()["categories"]:
        for p in cat["presets"]:
            catalog.normalize(cat["fields"], p["values"])   # an invalid select value raises ValueError
            assert not p.get("dropped"), f"{cat['id']}/{p['id']} unknown fields: {p['dropped']}"


def test_starter_presets_exist():
    cat = catalog.load_catalog()
    for cid, pids in cat["starter"].items():
        for pid in pids if isinstance(pids, list) else [pids]:
            assert catalog.preset(cid, pid), f"starter: {cid}/{pid} missing"


def test_paramfile_roundtrip():
    r = gen(build())
    text = paramfile.dumps(params(r), header="test")
    back = paramfile.loads(text)
    assert {k: pytest.approx(v) for k, v in back.items()} == params(r)


def test_need_input_not_silently_defaulted():
    # Holybro 2216 KV920: pole count not published -> the default of 14 must not be used
    motor = {"kv": 920, "_preset": "holybro_2216_kv920"}
    r = gen(build(motor=motor))
    assert any("is unknown" in w for w in r["warnings"])
    esc = {"protocol": "dshot600", "firmware": "blheli32", "bidir": True}
    r = gen(build(motor=motor, esc=esc))
    assert any("magnet poles" in e for e in r["errors"])
    r = gen(build(motor=dict(motor, poles=14), esc=esc))
    assert not r["errors"]


# ---------------------------------------------------------------- two-level warnings / consistency
def _alerts(r, level):
    return [a["msg"] for a in r["alerts"] if a["level"] == level]


def test_alert_levels_and_steps():
    comps = copy.deepcopy(BASE)
    comps["rc_receiver"] = None
    r = rules.generate(comps, version="4.7")
    crit = [a for a in r["alerts"] if a["level"] == "critical"]
    assert any("RC receiver" in a["msg"] and a["step"] == "rc_receiver" and not a["blocking"] for a in crit)
    assert all(a["level"] in ("critical", "caution") for a in r["alerts"])


def test_prop_overlap_is_critical():
    comps = copy.deepcopy(BASE)
    comps["frame"] = {**comps["frame"], "wheelbase_mm": 450}      # quad X: neighbouring motors ~318 mm
    comps["propeller"] = {**comps["propeller"], "diameter_in": 13}   # 330 mm
    r = rules.generate(comps, version="4.7")
    assert any("hit each other" in m for m in _alerts(r, "critical"))
    comps["propeller"]["diameter_in"] = 10
    assert not any("Propeller" in m for m in rules.generate(comps, version="4.7")["critical"])


def test_esc_undersized_is_critical():
    comps = copy.deepcopy(BASE)
    comps["esc"] = {**comps["esc"], "max_current_a": 20}
    comps["motor"] = {**comps["motor"], "max_current_a": 30}
    assert any(m.startswith("ESC:") for m in rules.generate(comps, version="4.7")["critical"])


def test_gps_default_is_cleared_on_empty_ports_in_front_of_the_receiver():
    """Found in the simulator: SERIAL3 has the GPS protocol by default, so a receiver on SERIAL4 was never looked for."""
    from app import rules
    fc = {"ports": "TELEM1=1, TELEM2=2, SPARE=3, GPS1=4"}
    parts = {"flight_controller": fc, "gps": [{"interface": "uart", "port": "GPS1", "compass": True}], "telemetry": [], "rc_receiver": []}
    r = gen(build(**parts))
    got = {p["name"]: p["value"] for p in r["params"]}
    assert not r["errors"] and got["SERIAL4_PROTOCOL"] == 5 and got["SERIAL3_PROTOCOL"] == -1
    r = gen(build(**{**parts, "telemetry": [{"port": "SPARE", "protocol": 2, "baud": 57}]}))
    assert {p["name"]: p["value"] for p in r["params"]}["SERIAL3_PROTOCOL"] == 2
