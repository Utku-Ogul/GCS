"""quadplane_adsb.yaml, area "quadplane": physical airframe -> parameters. The adapter below never looks at the expected values."""
import re
from pathlib import Path

import pytest
import yaml

from app import rules, versions

CASES = [c for c in yaml.safe_load((Path(__file__).parent / "quadplane_adsb.yaml").read_text(encoding="utf-8"))["cases"] if c["area"] == "quadplane"]
LAYOUT = {"quad X": "quad_x", "quad plus": "quad_plus", "hexa X": "hexa_x", "octa X": "octa_x", "tricopter": "tri",
          "tiltrotor": "quad_x", "tailsitter": "quad_x"}        # both are described as quad X in hover


def build(a: dict) -> dict:
    o = a["outputs"]
    how = {"tiltrotor": "tilt_all", "tailsitter": "tailsitter"}.get(a["lift_layout"], "separate" if a["forward_motor"] else "none")
    air = {"lift_layout": LAYOUT[a["lift_layout"]], "transition": how, "surfaces": "standard" if a["control_surfaces"] else "none",
           "lift_outputs": ",".join(str(v) for k, v in o.items() if k.startswith("lift_motor"))}
    for name, field in {"aileron": "out_1", "elevator": "out_2", "throttle": "out_3", "rudder": "out_4", "front_tilt": "out_tilt_1",
                        "rear_tilt": "out_tilt_2", "tail_tilt": "out_tail"}.items():
        if name in o:
            air[field] = o[name]
    esc = {"protocol": "dshot600", "firmware": "blheli32"} if a["esc"].startswith("DShot") else {"protocol": "pwm"}
    return {
        "vtol_frame": [air], "esc": [esc],
        "flight_controller": [{"ports": "TELEM1=1, GPS1=3", "iomcu": False}],
        "motor": [{"kv": 400, "poles": 14}], "propeller": [{"diameter_in": a["lift_propeller_in"]}],
        "battery": [{"chemistry": a["chemistry"].lower(), "cells": a["battery_cells"], "capacity_mah": 10000}],
        "power_module": [{"monitor": 4, "volt_mult": 18, "amp_per_volt": 36}], "gps": [{"interface": "uart", "port": "GPS1", "compass": True}],
        "telemetry": [{"port": "TELEM1", "protocol": 2, "baud": 57}],
    }


@pytest.mark.parametrize("c", CASES, ids=[c["id"] for c in CASES])
def test_quadplane_case(c):
    r = rules.generate(build(c["airframe"]), {}, c["firmware"])
    assert not r["errors"] and r["vehicle"] == "plane"
    got = {p["name"]: p["value"] for p in r["params"]}
    for name, want in c["expected_params"].items():
        assert got.get(name) == pytest.approx(want["value"]), name
    assert not set(c["forbidden_params"]) & set(got)


@pytest.mark.parametrize("version", versions.available_versions())
@pytest.mark.parametrize("c", CASES, ids=[c["id"] for c in CASES])
def test_every_name_exists_in_arduplane(c, version):
    for extra in ({}, {"_overrides": ""}):
        r = rules.generate({**build(c["airframe"]), **extra}, {}, version)
        assert [p["name"] for p in r["params"] if not p["known"]] == []
        assert not [p["name"] for p in r["params"] if re.match(r"MOT_|ATC_|FRAME_", p["name"])]


def test_no_plane_name_in_a_copter_build():
    comps = build(CASES[0]["airframe"])
    comps["frame"] = [{"frame_class": 1, "frame_type": 1}]
    del comps["vtol_frame"]
    r = rules.generate(comps, {}, None)
    assert not r["errors"] and r["vehicle"] == "copter" and not [p for p in r["params"] if p["name"].startswith("Q_")]


def air(**kw):
    comps = build(CASES[0]["airframe"])
    comps["vtol_frame"] = [{"lift_layout": "quad_x", **kw}]
    return rules.generate(comps, {}, "4.6")


def test_factory_values_of_a_vectored_tricopter():
    """HEEWING T1 Ranger VTOL, compared with the parameter file of the manufacturer (sources in catalog/research/vtol_frame.yaml)."""
    from app import catalog
    p = catalog.preset("vtol_frame", "heewing_t1_ranger_vtol")
    comps = build(CASES[0]["airframe"])
    comps["vtol_frame"] = [{**p["values"], "_preset": p["id"]}]
    r = rules.generate(comps, {}, "4.6")
    got = {x["name"]: x["value"] for x in r["params"]}
    want = {"SERVO1_FUNCTION": 4, "SERVO2_FUNCTION": 19, "SERVO4_FUNCTION": 21, "SERVO5_FUNCTION": 75, "SERVO6_FUNCTION": 76, "SERVO7_FUNCTION": 34,
            "SERVO8_FUNCTION": 33, "SERVO9_FUNCTION": 36, "Q_FRAME_CLASS": 7, "Q_TILT_ENABLE": 1, "Q_TILT_MASK": 3, "Q_TILT_TYPE": 2,
            "Q_M_PWM_MIN": 1000, "Q_M_PWM_MAX": 2000, "Q_TILT_YAW_ANGLE": 16}
    assert not r["errors"] and {k: got.get(k) for k in want} == want


def test_output_used_twice_is_an_error():
    assert air(out_1=5)["errors"]


def test_wrong_number_of_motor_outputs_is_an_error():
    assert air(lift_outputs="5,6,7")["errors"]


def test_unused_default_outputs_are_cleared():
    r = air(surfaces="elevon", transition="none")
    got = {p["name"]: p["value"] for p in r["params"]}
    assert (got["SERVO1_FUNCTION"], got["SERVO2_FUNCTION"], got["SERVO3_FUNCTION"], got["SERVO4_FUNCTION"]) == (77, 78, 0, 0)


def test_battery_actions_use_arduplane_numbers():
    got = {p["name"]: p["value"] for p in air()["params"]}
    assert (got["BATT_FS_LOW_ACT"], got["BATT_FS_CRT_ACT"]) == (1, 4)       # RTL, QLAND; on a copter 2 = RTL, 1 = land
