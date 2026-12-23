"""app/rules.py: builds that cannot work, found by trying them in the simulator or in the source of ArduPilot."""
import re
from pathlib import Path

import pytest

from app.rules import LAYOUTS
from tests.unit.test_unit_rules_builder import GPS, gen, values

ESC = {"protocol": "dshot600", "firmware": "blheli32"}
FLOW = {"flow_type": 7, "port": "GPS2"}
RANGE = {"rng_type": 20, "port": "UART6", "min_m": 0.2, "max_m": 8}


def said(r, word):
    return [a["level"] for a in r["alerts"] if word in a["msg"]]


@pytest.mark.parametrize("cls,layout,ok", [(1, 4, True), (1, 19, True), (1, 15, False), (2, 4, False), (2, 13, True), (3, 12, False), (3, 15, True), (4, 12, True), (4, 13, False),
                                           (5, 10, True), (5, 3, True), (7, 1, True), (12, 0, True), (12, 14, False), (14, 14, True), (14, 2, False)])
def test_motor_layout_that_ardupilot_does_not_have(cls, layout, ok):
    r = gen(frame={"frame_class": cls, "frame_type": layout})
    assert bool(said(r, "motor layout")) is not ok


def test_the_layouts_are_those_of_ardupilot():
    src = next((p for d in Path(__file__).resolve().parents if (p := d / "external/ardupilot/libraries/AP_Motors/AP_MotorsMatrix.cpp").is_file()), None)
    if src is None:
        pytest.skip("no ArduPilot source")
    number = {n: int(v) for n, v in re.findall(r"(MOTOR_FRAME_TYPE_\w+)\s*= (\d+)", src.with_name("AP_Motors_Class.h").read_text(encoding="utf-8"))}
    text = src.read_text(encoding="utf-8")
    for cls, name in {1: "quad", 2: "hexa", 3: "octa", 4: "octaquad", 12: "dodecahexa", 14: "deca"}.items():
        body = text.split(f"::setup_{name}_matrix(")[1].split("\nbool ")[0]
        assert LAYOUTS[cls] == {number[t] for t in re.findall(r"case (MOTOR_FRAME_TYPE_\w+):", body)}, name


@pytest.mark.parametrize("over,bad", [({"pwm_min": 1900, "pwm_max": 1100}, True), ({"pwm_min": 1000, "pwm_max": 1000}, True), ({"pwm_max": 990}, True),
                                      ({"pwm_min": 1100, "pwm_max": 1900}, False), ({}, False)])
def test_pwm_limits_the_wrong_way_round(over, bad):
    assert bool(said(gen(esc={"protocol": "pwm", "firmware": "unknown", **over}), "PWM limit")) is bad


@pytest.mark.parametrize("arm,low,bad", [(0.2, 0.1, True), (0.2, None, True), (None, 0.05, True), (0.1, 0.1, False), (None, None, False), (0.05, 0.12, False)])
def test_armed_speed_above_the_lowest_speed(arm, low, bad):
    assert bool(said(gen(motor={"kv": 880, "poles": 14, "spin_arm": arm, "spin_min": low}), "MOT_SPIN_ARM")) is bad


@pytest.mark.parametrize("bidir", [False, True])
def test_edt_needs_bidirectional_dshot(bidir):
    assert bool(said(gen(esc={**ESC, "edt": True, "bidir": bidir}), "EDT")) is not bidir


@pytest.mark.parametrize("kv,cells,prop,bad", [(2450, 12, 5, True), (2300, 6, 30, True), (1950, 6, 5, False), (2750, 4, 5.1, False), (880, 4, 10, False), (25000, 1, 1.22, False),
                                               (100, 12, 30, False), (4500, 4, 3, False)])
def test_propeller_tips_near_the_speed_of_sound(kv, cells, prop, bad):
    r = gen(motor={"kv": kv, "poles": 14}, propeller={"diameter_in": prop}, battery=[{"chemistry": "lipo", "cells": cells, "capacity_mah": 1500}])
    assert bool(said(r, "speed of sound")) is bad


@pytest.mark.parametrize("over,bad", [({}, True), ({"rangefinder": [RANGE]}, False), ({"rangefinder": [{**RANGE, "orient": 0}]}, True)])
def test_optical_flow_needs_the_height(over, bad):
    r = gen(optical_flow=[FLOW], **over)
    assert bool(said(r, "distance to the ground")) is bad
    assert any("EK3_SRC" in n for n in r["notes"])


def test_no_note_about_sources_that_are_set():
    r = gen(optical_flow=[FLOW], gps=[])
    assert values(r)["EK3_SRC1_VELXY"] == 5 and not any("also set the EK3_SRC" in n for n in r["notes"])


@pytest.mark.parametrize("a,b,bad", [({"rng_type": 25}, {"rng_type": 25}, True), ({"rng_type": 25, "addr": 16}, {"rng_type": 25, "addr": 17}, False), ({"rng_type": 25}, {"rng_type": 7}, False),
                                     ({"rng_type": 20, "port": "UART6"}, {"rng_type": 20, "port": "UART7"}, False)])
def test_two_equal_sensors_with_one_address(a, b, bad):
    assert bool(said(gen(rangefinder=[{"min_m": 0.2, "max_m": 8, **x} for x in (a, b)]), "same address")) is bad


@pytest.mark.parametrize("types,switch,bad", [((17, 18), 2, True), ((17, 18), 1, False), ((1, 1), 2, False)])
def test_moving_baseline_is_not_blended(types, switch, bad):
    gps = [{**GPS, "gps_type": t, "port": p, "pos_x": x, "pos_y": 0} for t, p, x in zip(types, ("GPS1", "GPS2"), (0.3, -0.3))]
    assert bool(said(gen({"gps_auto_switch": switch}, gps=gps), "blended")) is bad


@pytest.mark.parametrize("share,want", [(4000, 0.125), (900, 0.333)])
def test_hover_start_value_stays_in_the_range(share, want):
    r = gen({"initial_tune": True}, frame={"frame_class": 1, "frame_type": 1, "auw_g": 1500}, motor={"kv": 880, "poles": 14, "max_thrust_g": share})
    p = next(p for p in r["params"] if p["name"] == "MOT_THST_HOVER")
    assert p["value"] == pytest.approx(want) and p["issues"] == []
