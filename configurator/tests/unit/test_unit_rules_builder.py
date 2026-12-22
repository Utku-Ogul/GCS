"""app/rules.py: Builder (priorities, conflicts, serial ports, CAN drivers) and custom parameters.

Also holds the small helpers shared by the other test_unit_rules_*.py / test_unit_quadplane*.py files.
"""
import copy

import pytest

from app import rules
from app.rules import PRIO_FIELD, PRIO_OVERRIDE, PRIO_RULE, Builder, Part

VERSIONS = ["4.5", "4.6", "4.7"]
PORTS = "TELEM1=1, TELEM2=2, GPS1=3, GPS2=4, TELEM3=5, UART6=6, UART7=7, UART8=8, UART9=9"
FC = {"ports": PORTS, "iomcu": False, "can_ports": 2}
GPS = {"interface": "uart", "port": "GPS1", "gps_type": 1}
BASE = {
    "frame": {"frame_class": 1, "frame_type": 1},
    "flight_controller": FC,
    "esc": {"protocol": "dshot600", "firmware": "blheli32"},
    "motor": {"kv": 880, "poles": 14},
    "propeller": {"diameter_in": 10},
    "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}],
    "power_module": [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0, "needs_calibration": False}],
    "gps": [GPS],
    "rc_receiver": {"protocol": "crsf", "port": "TELEM2"},
}


def build(**over) -> dict:
    return copy.deepcopy({**BASE, **over})


def gen(opts=None, v="4.7", **over) -> dict:
    return rules.generate(build(**over), opts, v)


def values(result) -> dict:
    """name -> value; a name may exist only once, the .param file and the vehicle cannot hold two values."""
    names = [p["name"] for p in result["params"]]
    assert len(names) == len(set(names)), sorted(n for n in names if names.count(n) > 1)
    return {p["name"]: p["value"] for p in result["params"]}


def ok(opts=None, v="4.7", **over) -> dict:
    """Parameters of a build that must have no blocking error."""
    r = gen(opts, v, **over)
    assert r["errors"] == []
    return values(r)


def has(messages, *words) -> bool:
    return any(all(w in m for w in words) for m in messages)


def builder(ports=None, **kw) -> Builder:
    return Builder(ports=ports or {"TELEM1": 1, "TELEM2": 2, "GPS1": 3}, **kw)


# ---------------------------------------------------------------- set(): priorities
def test_a_value_is_stored_as_float_with_its_origin():
    b = builder()
    b.set("A", 3, "ESC", "why")
    p = b.params["A"]
    assert (p.name, p.value, type(p.value), p.source, p.reason, p.prio) == ("A", 3.0, float, "ESC", "why", PRIO_RULE)


@pytest.mark.parametrize("low,high", [(PRIO_RULE, PRIO_FIELD), (PRIO_FIELD, PRIO_OVERRIDE), (PRIO_RULE, PRIO_OVERRIDE)])
@pytest.mark.parametrize("high_first", [False, True])
def test_the_higher_priority_wins_in_any_order(low, high, high_first):
    b = builder()
    calls = [(1, "low", low), (2, "high", high)]
    for v, src, prio in reversed(calls) if high_first else calls:
        b.set("A", v, src, "", prio)
    assert b.params["A"].value == 2 and b.params["A"].source == "high" and not b.errors
    assert bool(b.notes) is (not high_first)                  # overriding a suggestion is told to the user
    if b.notes:
        assert "2" in b.notes[0] and "1" in b.notes[0] and "overrode" in b.notes[0]


def test_overriding_with_the_same_value_needs_no_note():
    b = builder()
    b.set("A", 1, "rule", "")
    b.set("A", 1, "user", "", PRIO_OVERRIDE)
    assert not b.notes and b.params["A"].prio == PRIO_OVERRIDE


@pytest.mark.parametrize("prio", [PRIO_RULE, PRIO_FIELD, PRIO_OVERRIDE])
def test_two_different_values_of_the_same_priority_are_a_blocking_conflict(prio):
    b = builder()
    b.set("A", 1, "ESC", "", prio)
    b.set("A", 2, "Motor", "", prio)
    assert len(b.errors) == 1 and has(b.errors, "Conflict", "A", "ESC", "Motor")
    assert b.params["A"].value == 1


def test_the_same_value_twice_is_no_conflict():
    b = builder()
    b.set("A", 0.1 + 0.2, "x", "")
    b.set("A", 0.3, "y", "")
    assert not b.errors and not b.notes


@pytest.mark.parametrize("a,c", [(0, 1e-3), (1, 1.001), (1000, 1001), (-1, 1)])
def test_close_but_different_values_do_conflict(a, c):
    b = builder()
    b.set("A", a, "x", "")
    b.set("A", c, "y", "")
    assert len(b.errors) == 1


@pytest.mark.parametrize("name,value,expected", [
    ("MOT_THST_EXPO", .5, ("Q_M_THST_EXPO", .5)), ("ATC_ACC_P_MAX", 9, ("Q_A_ACC_P_MAX", 9)), ("FS_THR_ENABLE", 3, ("THR_FAILSAFE", 1)),
    ("ACRO_Y_RATE", 90, None), ("BATT_CAPACITY", 5000, ("BATT_CAPACITY", 5000))])
def test_plane_builds_translate_copter_names(name, value, expected):
    b = builder(vehicle="plane")
    b.set(name, value, "x", "")
    assert {k: p.value for k, p in b.params.items()} == ({expected[0]: expected[1]} if expected else {})


def test_plane_builds_keep_the_name_the_user_typed():
    b = builder(vehicle="plane")
    b.set("ACRO_Y_RATE", 90, "x", "", PRIO_OVERRIDE)
    assert b.params["ACRO_Y_RATE"].value == 90


# ---------------------------------------------------------------- set_bits()
def test_bits_are_added_to_the_default_and_to_each_other():
    b = builder()
    b.set_bits("RC_OPTIONS", 1 << 9, "x", "one", 32)
    assert b.params["RC_OPTIONS"].value == 32 | 512
    b.set_bits("RC_OPTIONS", 1 << 13, "y", "two", 32)
    p = b.params["RC_OPTIONS"]
    assert p.value == 32 | 512 | 8192 and p.bits == 512 | 8192 and p.base == 32 and p.reason == "one; two"


def test_setting_the_same_bit_twice_does_not_add_it_twice():
    b = builder()
    for _ in range(2):
        b.set_bits("RC_OPTIONS", 1 << 9, "x", "", 32)
    assert b.params["RC_OPTIONS"].value == 32 | 512


def test_bits_never_change_an_explicit_value():
    b = builder()
    b.set("RC_OPTIONS", 7, "user", "", PRIO_OVERRIDE)
    b.set_bits("RC_OPTIONS", 512, "x", "", 32)
    assert b.params["RC_OPTIONS"].value == 7 and b.params["RC_OPTIONS"].bits is None


def test_an_override_replaces_a_bit_value_completely():
    p = ok(rc_receiver={"protocol": "elrs", "port": "TELEM2", "_overrides": "RC_OPTIONS=1"})
    assert p["RC_OPTIONS"] == 1


# ---------------------------------------------------------------- serial ports
def test_uart_returns_the_serial_number_and_remembers_the_owner():
    b = builder()
    assert b.uart("gps1", "GPS") == 3 and b.used_ports == {3: "GPS"} and b.part_serial == {"GPS": 3} and not b.errors


@pytest.mark.parametrize("label,word", [("", "select"), (None, "select"), ("TELEM9", "not defined")])
def test_uart_without_a_valid_port_is_an_error(label, word):
    b = builder()
    assert b.uart(label, "GPS") is None and has(b.errors, "GPS", word) and not b.used_ports


def test_a_port_can_have_one_owner_only():
    b = builder()
    b.uart("GPS1", "GPS")
    assert b.uart("GPS1", "Lidar") is None and has(b.errors, "Lidar", "GPS1", "SERIAL3", "GPS") and b.used_ports[3] == "GPS"


def test_two_labels_of_the_same_serial_number_collide():
    r = gen(flight_controller=dict(FC, ports="TELEM1=1, TELEM2=2, GPS1=1"), telemetry=[{"port": "TELEM1"}])
    assert has(r["errors"], "SERIAL1", "already used")


@pytest.mark.parametrize("proto", sorted(rules.SHAREABLE_PROTOCOLS))
def test_message_protocols_may_share_a_port(proto):
    b = builder()
    assert b.serial("TELEM1", proto, 115, "A", "x") == 1 and b.serial("telem1", proto, 115, "B", "x") == 1
    assert not b.errors and b.part_serial == {"A": 1, "B": 1}


@pytest.mark.parametrize("proto", [rules.P_GPS, rules.P_RANGEFINDER, rules.P_ESC_TELEM, rules.P_FLOW, rules.P_RCIN])
def test_point_to_point_protocols_may_not(proto):
    b = builder()
    b.serial("TELEM1", proto, 115, "A", "x")
    assert b.serial("TELEM1", proto, 115, "B", "x") is None and len(b.errors) == 1


def test_different_protocols_on_one_port_are_an_error():
    b = builder()
    b.serial("TELEM1", 2, 57, "A", "x")
    assert b.serial("TELEM1", 5, 57, "B", "x") is None
    assert b.params["SERIAL1_PROTOCOL"].value == 2 and len(b.errors) == 1


@pytest.mark.parametrize("proto,number", [("MAVLINK2", 2), ("GPS", 5), ("RANGEFINDER", 9), ("ESC_TELEM", 16), ("FLOW", 18), ("RCIN", 23)])
def test_protocol_numbers_are_those_of_ardupilot(proto, number):
    from app import versions
    names = {"MAVLINK2": "MAVLink2", "GPS": "GPS", "RANGEFINDER": "Rangefinder", "ESC_TELEM": "ESC Telemetry", "FLOW": "OpticalFlow", "RCIN": "RCIN"}
    assert getattr(rules, f"P_{proto}") == number
    for v in VERSIONS:
        assert versions.metadata(v)["SERIAL2_PROTOCOL"]["v"][str(number)] == names[proto]


def test_no_baud_is_written_when_the_protocol_defines_it():
    b = builder()
    b.serial("TELEM1", 23, None, "RC", "x")
    assert "SERIAL1_BAUD" not in b.params and b.params["SERIAL1_PROTOCOL"].value == 23


# ---------------------------------------------------------------- CAN
def fc(can=2):
    return Part("flight_controller", 1, {"can_ports": can}, "Flight Controller")


def test_devices_of_one_protocol_share_the_driver():
    b = builder()
    assert rules._require_can(b, fc(), 1, "GPS") == 1 and rules._require_can(b, fc(), 2, "ESC") == 1
    assert {k: p.value for k, p in b.params.items()} == {"CAN_P1_DRIVER": 1, "CAN_P2_DRIVER": 1, "CAN_D1_PROTOCOL": 1}


def test_another_protocol_gets_its_own_driver():
    b = builder()
    rules._require_can(b, fc(), 1, "GPS")
    assert rules._require_can(b, fc(), 2, "Radar", 7) == 2
    assert {k: p.value for k, p in b.params.items()} == {"CAN_P1_DRIVER": 1, "CAN_D1_PROTOCOL": 1, "CAN_P2_DRIVER": 2, "CAN_D2_PROTOCOL": 7}


def test_two_protocols_on_one_bus_are_an_error():
    b = builder()
    rules._require_can(b, fc(), 1, "GPS")
    assert rules._require_can(b, fc(), 1, "Radar", 7) is None
    assert has(b.errors, "Radar", "CAN1", "DroneCAN", "Ainstein") and b.params["CAN_D1_PROTOCOL"].value == 1


@pytest.mark.parametrize("ports,port,fine", [(0, 1, False), (1, 1, True), (1, 2, False), (2, 2, True), (3, 3, True)])
def test_the_board_must_have_the_can_port(ports, port, fine):
    b = builder()
    assert (rules._require_can(b, fc(ports), port, "GPS") is not None) is fine and bool(b.errors) is not fine
    assert bool(b.params) is fine


# ---------------------------------------------------------------- custom parameters and fields
def test_override_is_marked_and_beats_rule_and_field():
    r = gen(motor={"kv": 880, "thst_expo": .3, "_overrides": "mot_thst_expo = 0.4  # bench test"})
    p = next(x for x in r["params"] if x["name"] == "MOT_THST_EXPO")
    assert p["value"] == .4 and p["override"] and p["known"] and "custom" in p["source"]


def test_different_custom_values_on_two_parts_are_a_conflict():
    r = gen(motor={"kv": 880, "_overrides": "LOIT_SPEED=500"}, esc=dict(BASE["esc"], _overrides="LOIT_SPEED=900"))
    assert has(r["errors"], "Conflict", "LOIT_SPEED")


@pytest.mark.parametrize("v", VERSIONS)
def test_an_unknown_custom_parameter_is_reported(v):
    r = gen(v=v, motor={"kv": 880, "_overrides": "NOT_A_PARAM=1"})
    p = next(x for x in r["params"] if x["name"] == "NOT_A_PARAM")
    assert not p["known"] and has(r["warnings"], "NOT_A_PARAM", v)


@pytest.mark.parametrize("line", ["ATC_RAT_PIT_P", "=5", "ATC_RAT_PIT_P=", "ATC_RAT_PIT_P=abc", "ATC_RAT_PIT_P:0.1", "ATC_RAT_PIT_P=0.1.2"])
def test_a_bad_custom_line_blocks_the_build(line):
    r = gen(motor={"kv": 880, "_overrides": line})
    assert has(r["errors"], "Motor", "not understood") and any(a["blocking"] for a in r["alerts"])


@pytest.mark.parametrize("v,typed,name,value", [
    ("4.5", "ATC_ACCEL_P_MAX=50000", "ATC_ACCEL_P_MAX", 50000), ("4.6", "ATC_ACCEL_Y_MAX=10000", "ATC_ACCEL_Y_MAX", 10000),
    ("4.7", "ATC_ACCEL_P_MAX=50000", "ATC_ACC_P_MAX", 500), ("4.5", "GPS_TYPE=2", "GPS_TYPE", 2)])
def test_custom_value_wins_with_the_name_of_any_version(v, typed, name, value):
    got = [p["value"] for p in gen(v=v, motor={"kv": 880, "_overrides": typed})["params"] if p["name"] == name]
    assert got == [value]


@pytest.mark.parametrize("v,name,value", [("4.5", "RTL_ALT", 3000), ("4.6", "RTL_ALT", 3000), ("4.7", "RTL_ALT_M", 30)])
@pytest.mark.parametrize("typed", ["RTL_ALT=3000", "RTL_ALT_M=30"])
def test_custom_altitude_is_converted_between_cm_and_m(v, name, value, typed):
    """1:100 mistakes: 30 cm instead of 30 m of return altitude."""
    r = gen(v=v, motor={"kv": 880, "_overrides": typed})
    p = values(r)
    if typed.startswith("RTL_ALT_M") or v == "4.7":
        assert p[name] == value
    assert ("RTL_ALT" in p) != ("RTL_ALT_M" in p) and p.get(name) == value


@pytest.mark.parametrize("v", ["nan", "inf", "-inf", "1e999"])
def test_custom_value_must_be_a_finite_number(v):
    assert gen(motor={"kv": 880, "_overrides": f"ATC_THR_MIX_MAN={v}"})["errors"]


def test_field_of_a_part_without_port_is_not_applied():
    b = builder()
    part = Part("telemetry", 1, {"ser_options": 4}, "Telemetry Radio")
    rules.apply_field_params(b, part)
    assert not b.params and has(b.warnings, "Telemetry Radio", "no port")
    b.part_serial["Telemetry Radio"] = 2
    rules.apply_field_params(b, part)
    assert b.params["SERIAL2_OPTIONS"].value == 4


def test_empty_and_text_fields_write_nothing():
    b = builder()
    rules.apply_field_params(b, Part("battery", 1, {"low_mah": None, "crt_mah": None, "chemistry": "lipo"}, "Battery"))
    assert not b.params


@pytest.mark.parametrize("n,name", [(1, "BATT_LOW_MAH"), (2, "BATT2_LOW_MAH")])
def test_instance_number_in_the_parameter_name(n, name):
    b = builder()
    rules.apply_field_params(b, Part("battery", n, {"low_mah": 700}, "Battery"))
    assert {k: p.value for k, p in b.params.items()} == {name: 700} and b.params[name].prio == PRIO_FIELD


def test_part_get_treats_none_as_missing():
    p = Part("x", 1, {"a": None, "b": 0}, "x")
    assert p.get("a", 5) == 5 and p.get("b", 5) == 0 and p.get("c") is None
    assert p["b"] == 0
