"""Properties that must hold for every build, whatever the combination of parts."""
import copy
import json
import math

from hypothesis import given, settings
from hypothesis import strategies as st

from app import catalog, paramfile, rules, versions
from test_unit_rules_builder import PORTS, VERSIONS, values
from test_unit_rules_motors import functions

LABELS = [p.split("=")[0].strip() for p in PORTS.split(",")]
# Advisory ranges of the documentation that a correct value can leave: a battery with very few or very many cells, and
# Q_ASSIST_SPEED = -1, the documented way to switch the assistance off. Rate filters (_FLTx): 0 = off; 2 Hz for the yaw error
# filter is below the documented 5 Hz, but near the default of 2.5 Hz (see versions.validate).
ADVISORY = {"MOT_BAT_VOLT_MAX", "MOT_BAT_VOLT_MIN", "Q_M_BAT_VOLT_MAX", "Q_M_BAT_VOLT_MIN", "Q_ASSIST_SPEED"}


def pick(cat, fid):
    f = next(x for x in catalog.category(cat)["fields"] if x["id"] == fid)
    return st.sampled_from([o["value"] for o in f["options"]])


@st.composite
def builds(draw, plane=None):
    """Realistic builds; every serial device gets a port of its own."""
    version = draw(st.sampled_from(VERSIONS))
    free = draw(st.permutations(LABELS))
    port = iter(free).__next__
    maybe = lambda s: draw(st.none() | s)                                       # noqa: E731
    plane = draw(st.booleans()) if plane is None else plane
    cells = draw(st.integers(2, 12))
    proto = draw(pick("esc", "protocol"))
    esc = {"protocol": proto, "firmware": draw(pick("esc", "firmware")), "bidir": draw(st.booleans()), "edt": draw(st.booleans()),
           "reversed": draw(st.sampled_from(["", "1", "2,4", "1 3"])) if not plane else "", "can_port": draw(st.sampled_from([1, 2])),
           "pwm_min": draw(st.sampled_from([0, 1000, 1100])), "pwm_max": draw(st.sampled_from([0, 1940, 2000]))}
    if draw(st.booleans()):
        esc |= {"serial_telem": True, "telem_port": port()}
    c = {"flight_controller": {"ports": PORTS, "iomcu": draw(st.booleans()), "can_ports": 2}, "esc": esc,
         "motor": {"kv": draw(st.integers(50, 5000)), "poles": 14, "spin_arm": maybe(st.sampled_from([.05, .1])), "thst_expo": maybe(st.sampled_from([0, .5, 1]))},
         "propeller": {"diameter_in": draw(st.floats(2, 60).map(lambda x: round(x, 1)))},
         "battery": [{"chemistry": draw(pick("battery", "chemistry")), "cells": cells, "capacity_mah": draw(st.integers(100, 200000))}],
         "power_module": [{"monitor": draw(st.sampled_from([4, 3, 21, 7, 0, 8])), "volt_mult": 18.0, "amp_per_volt": maybe(st.just(36.0))}]}
    if plane:
        c["vtol_frame"] = {"lift_layout": draw(st.sampled_from(["quad_x", "tri"])), "transition": draw(pick("vtol_frame", "transition").filter(lambda t: t != "tailsitter")),
                           "surfaces": draw(pick("vtol_frame", "surfaces")), "rtl_mode": draw(pick("vtol_frame", "rtl_mode"))}
    else:
        c["frame"] = {"frame_class": draw(st.sampled_from([1, 2, 3, 4, 5, 12, 14])), "frame_type": 1, "motor_output_start": draw(st.sampled_from([1, 9]))}
    if draw(st.booleans()):
        c["gps"] = [{"interface": "uart", "port": port(), "gps_type": 1, "baud": draw(pick("gps", "baud")), "compass": draw(st.booleans())}
                    for _ in range(draw(st.integers(1, 2)))]
    if draw(st.booleans()):
        c["rc_receiver"] = {"protocol": draw(pick("rc_receiver", "protocol").filter(lambda p: p != "ppm")), "port": (p := port()), "port_rcin": p,
                            "fs_action": draw(pick("rc_receiver", "fs_action"))}
    if draw(st.booleans()):
        c["telemetry"] = [{"port": port(), "protocol": draw(pick("telemetry", "protocol")), "baud": draw(pick("telemetry", "baud"))}]
    if draw(st.booleans()):
        # not the CAN sensors, those that need a pin, and those the firmware does not know (the form warns about them)
        known = versions.metadata(version)["RNGFND1_TYPE"]["v"]
        c["rangefinder"] = [{"rng_type": draw(pick("rangefinder", "rng_type").filter(lambda t: t not in (1, 5, 30, 33, 34, 38, 39, 44) and str(t) in known)), "port": port(), "min_m": .1, "max_m": 40}]
    if draw(st.booleans()):
        c["optical_flow"] = {"flow_type": draw(pick("optical_flow", "flow_type")), "port": port()}
    opts = {"initial_tune": draw(st.booleans()), "failsafes": draw(st.booleans()), "fence": draw(st.booleans()), "fence_alt_max": draw(st.integers(10, 1000)),
            "fence_radius": draw(st.integers(30, 10000)), "nav_source": draw(st.sampled_from(["gps", "flow"]))}
    return c, opts, version


@given(builds())
@settings(max_examples=250, deadline=None)
def test_every_valid_build(b):
    comps, opts, v = b
    before = copy.deepcopy(comps)
    r = rules.generate(comps, opts, v)
    assert comps == before                                                      # the saved build is not changed
    assert r["errors"] == []                                                    # nothing in the strategy is wrong: a false error blocks a good build
    p = values(r)                                                               # each name once
    vehicle = r["vehicle"]
    meta = versions.metadata(v, vehicle)
    for x in r["params"]:
        name, value = x["name"], x["value"]
        assert name in meta and x["known"], name
        assert type(value) is float and math.isfinite(value) and len(name) <= 16
        if "r" in meta[name] and name not in ADVISORY and not name.endswith("RAT_YAW_FLTE") and not ("_FLT" in name and value == 0):
            assert meta[name]["r"][0] <= value <= meta[name]["r"][1], (name, value, meta[name]["r"])
        if "b" in meta[name]:
            assert value >= 0 and int(value) & ~sum(1 << int(i) for i in meta[name]["b"]) == 0, (name, value)
        elif "v" in meta[name] and "r" not in meta[name] and all(k.lstrip("-").isdigit() for k in meta[name]["v"]):
            assert str(int(value)) in meta[name]["v"], (name, value)
    # outputs: one motor, one output
    fn = [f for f in functions(p).values() if f]
    assert len(fn) == len(set(fn))
    # serial ports: every device has its own port with its own protocol
    rcin = [k for k, x in p.items() if k.endswith("_PROTOCOL") and k.startswith("SERIAL") and x == 23]
    assert len(rcin) <= 1
    # battery failsafe: critical below low, below the takeoff voltage, below a full battery
    if "BATT_LOW_VOLT" in p:
        full = p["MOT_BAT_VOLT_MAX" if vehicle == "copter" else "Q_M_BAT_VOLT_MAX"]
        assert 0 < p["BATT_CRT_VOLT"] < p["BATT_LOW_VOLT"] < p["BATT_ARM_VOLT"] < full
        assert ("BATT_FS_LOW_ACT" in p) is ("BATT_FS_CRT_ACT" in p) is opts["failsafes"]
        assert not opts["failsafes"] or p["BATT_FS_LOW_ACT"] * p["BATT_FS_CRT_ACT"] > 0
    else:
        assert any("battery failsafe does not work" in m for m in r["critical"])
    json.dumps(r, allow_nan=False)                                              # goes to the browser as JSON


@given(builds())
@settings(max_examples=40, deadline=None)
def test_generation_is_deterministic_and_the_order_of_the_parts_does_not_matter(b):
    comps, opts, v = b
    a = rules.generate(comps, opts, v)
    assert rules.generate(copy.deepcopy(comps), dict(opts), v) == a
    assert rules.generate(dict(reversed(comps.items())), opts, v) == a


@given(builds())
@settings(max_examples=60, deadline=None)
def test_the_file_contains_the_same_values_as_the_screen(b):
    p = values(rules.generate(*b))
    back = paramfile.loads(paramfile.dumps(p, "x"))
    assert back.keys() == p.keys()
    for k in p:
        assert math.isclose(back[k], p[k], rel_tol=1e-5, abs_tol=1e-9), k


@given(builds(plane=False))
@settings(max_examples=60, deadline=None)
def test_all_firmware_versions_describe_the_same_aircraft(b):
    """Converted back to the names and units of 4.7 the three versions must be equal."""
    comps, opts, _v = b
    per = [{(c := versions.to_version(k, x, "4.7"))[0]: c[1] for k, x in values(rules.generate(comps, opts, v)).items()} for v in VERSIONS]
    assert per[0].keys() == per[1].keys() == per[2].keys()
    for k in per[0]:
        assert math.isclose(per[0][k], per[2][k], rel_tol=1e-6, abs_tol=1e-6) and math.isclose(per[1][k], per[2][k], rel_tol=1e-6, abs_tol=1e-6), k


JUNK = st.none() | st.booleans() | st.integers(-10, 100) | st.text(max_size=5) | st.lists(st.integers(0, 40), max_size=3)


@given(st.sampled_from(["gps", "telemetry", "companion", "rc_receiver", "rangefinder", "optical_flow"]), st.data())
@settings(max_examples=150, deadline=None)
def test_wrong_types_give_a_message_not_an_exception(cat, data):
    """Fields of the optional parts with values from a damaged or hand-edited build file."""
    from test_unit_rules_builder import build
    ids = [f["id"] for f in catalog.category(cat)["fields"]]
    part = data.draw(st.dictionaries(st.sampled_from(ids), JUNK, max_size=4))
    r = rules.generate(build(**{cat: [part]}), {}, "4.7")
    assert r["params"] or r["errors"]
    if r["errors"]:
        assert any(a["blocking"] for a in r["alerts"])
