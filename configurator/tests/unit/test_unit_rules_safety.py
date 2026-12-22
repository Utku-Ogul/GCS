"""Failsafe and fence options, alerts, templates and the shape of the result."""
import pytest

from app import catalog, rules, vehicle, versions
from app.i18n import LANG
from test_unit_rules_builder import BASE, FC, VERSIONS, build, gen, has, ok, values

TEL = [{"port": "TELEM1"}]


def option(v, name, value, firmware="copter") -> str:
    return versions.metadata(v, firmware)[name]["v"][str(int(value))]


# ---------------------------------------------------------------- failsafes
@pytest.mark.parametrize("v", VERSIONS)
def test_battery_failsafe_returns_then_lands(v):
    p = ok(v=v)
    assert option(v, "BATT_FS_LOW_ACT", p["BATT_FS_LOW_ACT"]) == "RTL" and option(v, "BATT_FS_CRT_ACT", p["BATT_FS_CRT_ACT"]) == "Land"


@pytest.mark.parametrize("v,name", [("4.5", "SYSID_MYGCS"), ("4.6", "SYSID_MYGCS"), ("4.7", "MAV_GCS_SYSID")])
def test_gcs_failsafe_watches_this_station(v, name):
    """With the default 255 the vehicle would not notice that this program is gone."""
    r = gen(v=v, telemetry=TEL)
    p = values(r)
    assert option(v, "FS_GCS_ENABLE", p["FS_GCS_ENABLE"]) == "RTL" and p[name] == vehicle.SOURCE_SYSTEM
    assert has(r["warnings"], "255", str(vehicle.SOURCE_SYSTEM))


def test_gcs_failsafe_needs_a_telemetry_link():
    assert "FS_GCS_ENABLE" not in ok() and "MAV_GCS_SYSID" not in ok()


def test_failsafes_off():
    p = ok({"failsafes": False}, telemetry=TEL)
    assert not {"BATT_FS_LOW_ACT", "BATT_FS_CRT_ACT", "FS_GCS_ENABLE", "MAV_GCS_SYSID"} & p.keys()
    assert p["BATT_LOW_VOLT"] == pytest.approx(14.4) and p["FS_THR_ENABLE"] == 1


@pytest.mark.parametrize("low,crt", [(3, 5), (1, 1), (0, 0)])
def test_the_chosen_battery_actions_win(low, crt):
    p = ok(battery=[dict(BASE["battery"][0], fs_low_act=low, fs_crt_act=crt)])
    assert (p["BATT_FS_LOW_ACT"], p["BATT_FS_CRT_ACT"]) == (low, crt)


@pytest.mark.parametrize("act", [0, 1, 3, 4, 5, 6, 7])
def test_the_chosen_gcs_action_wins(act):
    assert ok(telemetry=[dict(TEL[0], gcs_failsafe=act)])["FS_GCS_ENABLE"] == act


# ---------------------------------------------------------------- fence
def test_fence_with_position():
    p = ok({"fence_alt_max": 60, "fence_radius": 200})
    assert {k: p[k] for k in p if k.startswith("FENCE")} == {"FENCE_ENABLE": 1, "FENCE_TYPE": 7, "FENCE_ACTION": 1, "FENCE_ALT_MAX": 60, "FENCE_RADIUS": 200}


@pytest.mark.parametrize("v", VERSIONS)
def test_fence_without_position_limits_the_altitude_and_lands(v):
    r = gen({"fence_alt_max": 60}, v, gps=None)
    p = values(r)
    assert {k: p[k] for k in p if k.startswith("FENCE")} == {"FENCE_ENABLE": 1, "FENCE_TYPE": 1, "FENCE_ACTION": 2, "FENCE_ALT_MAX": 60}
    assert option(v, "FENCE_ACTION", 2) == "Always Land" and has(r["warnings"], "Geofence: no GPS")


def test_fence_defaults_and_off():
    p = ok()
    assert p["FENCE_ALT_MAX"] == 120 and p["FENCE_RADIUS"] == 150
    assert not any(k.startswith("FENCE") for k in ok({"fence": False}))


@pytest.mark.parametrize("empty", [None, ""])
def test_empty_fence_limits_use_the_default_not_zero(empty):
    p = ok({"fence_alt_max": empty, "fence_radius": empty})
    assert p["FENCE_ALT_MAX"] == 120 and p["FENCE_RADIUS"] == 150


@pytest.mark.parametrize("opts", [{"fence_alt_max": -5}, {"fence_alt_max": 0}, {"fence_alt_max": "nan"}, {"fence_radius": 0}, {"fence_radius": 1e9}])
def test_impossible_fence_limits_are_refused(opts):
    assert gen(opts)["errors"]


@pytest.mark.parametrize("opts", [{"fence_alt_max": "high"}, {"nav_source": "vision"}, {"gps_auto_switch": 9}, {"fence_radius": [1]}])
def test_wrong_option_is_a_message(opts):
    r = gen(opts)
    assert has(r["errors"], "Options") and not r["params"]


# ---------------------------------------------------------------- required parts
@pytest.mark.parametrize("cat,title", [("frame", "Frame"), ("flight_controller", "Flight Controller"), ("esc", "ESC"), ("motor", "Motor"), ("propeller", "Propeller"),
                                       ("battery", "Battery"), ("power_module", "Power Module")])
@pytest.mark.parametrize("empty", [None, [], [None]])
def test_a_missing_part_blocks_and_writes_nothing(cat, title, empty):
    r = gen(**{cat: empty})
    assert has(r["errors"], "Required part missing", title) and r["params"] == [] and r["files"] == []


def test_an_empty_build_lists_every_missing_part():
    r = rules.generate({}, None, "4.7")
    assert len(r["errors"]) == 7 and not r["params"]


def test_unknown_categories_and_fields_are_ignored():
    assert ok(parachute=[{"x": 1}], motor=dict(BASE["motor"], colour="red")) == ok()


@pytest.mark.parametrize("cat", ["motor", "propeller", "frame", "gps"])
def test_a_list_and_a_single_part_are_the_same(cat):
    single = BASE[cat][0] if isinstance(BASE[cat], list) else BASE[cat]
    assert ok(**{cat: single}) == ok(**{cat: [single]})


# ---------------------------------------------------------------- result
@pytest.mark.parametrize("asked,used", [(None, "4.7"), ("", "4.7"), ("4.5.7", "4.5"), ("4.6.3", "4.6"), ("4.7.1", "4.7"), ("4.9", "4.7"), ("4.0", "4.5"), ("5.0.0", "4.7")])
def test_firmware_version(asked, used):
    r = rules.generate(build(), {}, asked)
    assert r["version"] == used and r["vehicle"] == "copter" and r["firmware"] == "ArduCopter"
    assert ("ATC_ACC_P_MAX" in values(r)) is (used == "4.7")


@pytest.mark.parametrize("bad", ["latest", "x4.7", "4"])
def test_unreadable_version_is_refused(bad):
    with pytest.raises(ValueError):
        rules.generate(build(), {}, bad)


def test_result_shape():
    r = gen()
    assert [p["name"] for p in r["params"]] == sorted(p["name"] for p in r["params"])
    for p in r["params"]:
        assert p.keys() >= {"name", "value", "source", "reason", "bits", "base", "override", "issues", "known", "title", "units", "reboot"}
        assert p["known"] and p["source"] and p["reason"] and p["title"]


def test_messages_are_not_repeated():
    r = gen(power_module=[{"monitor": 0}], rc_receiver=None, telemetry=TEL)
    for key in ("warnings", "critical", "notes"):
        assert len(r[key]) == len(set(r[key])) > 0


def test_alert_levels():
    r = gen(rc_receiver=None, power_module=[{"monitor": 9}])
    by = {(a["level"], a["blocking"]) for a in r["alerts"]}
    assert ("critical", True) in by and ("critical", False) in by
    assert [a["msg"] for a in r["alerts"] if a["blocking"]] == r["errors"]
    assert [a["msg"] for a in r["alerts"] if a["level"] == "critical" and not a["blocking"]] == r["critical"]
    assert [a["msg"] for a in r["alerts"] if a["level"] == "caution"] == r["warnings"]


STEPS = [
    ({"propeller": {"diameter_in": None}}, "propeller"), ({"motor": {"kv": None}}, "motor"), ({"battery": [{"cells": 4}]}, "battery"),
    ({"power_module": [{"monitor": 4}]}, "power_module"), ({"rc_receiver": {"protocol": "crsf", "port": "X"}}, "rc_receiver"),
    ({"telemetry": [{"port": "X"}]}, "telemetry"), ({"companion": {"port": "X"}}, "companion"),
    ({"rangefinder": [{"rng_type": 20, "min_m": 5, "max_m": 1}]}, "rangefinder"), ({"optical_flow": {"flow_type": 4, "port": "X"}}, "optical_flow"),
    ({"flight_controller": dict(FC, ports="X")}, "flight_controller"), ({"esc": {"protocol": "x"}}, "esc"), ({"gps": [{"interface": "uart", "port": "X"}]}, "gps"),
    ({"frame": {"frame_class": 15, "motors": [{"angle": 0, "dir": "cw"}]}}, "frame")]


@pytest.mark.parametrize("over,step", STEPS, ids=[s for _o, s in STEPS])
@pytest.mark.parametrize("lang", ["en", "tr"])
def test_a_blocking_message_leads_to_its_step(over, step, lang):
    token = LANG.set(lang)
    try:
        r = gen(**over)
    finally:
        LANG.reset(token)
    assert step in [a["step"] for a in r["alerts"] if a["blocking"]], r["errors"]


def test_unknown_message_has_no_step():
    assert rules._step_of("Something else") is None


def test_language_changes_texts_but_never_values():
    en = gen(telemetry=TEL)
    token = LANG.set("tr")
    try:
        tr = gen(telemetry=TEL)
    finally:
        LANG.reset(token)
    assert values(en) == values(tr) and en["warnings"] != tr["warnings"]


# ---------------------------------------------------------------- templates
def test_unverified_template_warns():
    pr = next(p for p in catalog.category("power_module")["presets"] if p["id"] == "pm_3dr")
    r = gen(power_module=[dict(pr["values"], _preset="pm_3dr")])
    assert has(r["warnings"], "not verified", "Power Module")
    assert not has(gen()["warnings"], "not verified")


def test_an_unknown_template_name_is_harmless():
    assert ok(motor=dict(BASE["motor"], _preset="deleted_long_ago")) == ok()


@pytest.mark.parametrize("cat", catalog.ORDER)
def test_choosing_a_template_never_crashes(cat):
    """Straight after the choice the unknown values are still empty: a message is right, an exception (server error) is not."""
    crashed = []
    for pr in catalog.category(cat)["presets"]:
        if pr["id"] in ("holybro_pmw3901", "custom_scripting_matrix"):
            continue                                  # see the tests below
        over = {cat: [dict(pr["values"], _preset=pr["id"])]}
        if cat == "flight_controller":
            over |= {"gps": None, "rc_receiver": None}
        try:
            r = gen(**over)
        except Exception as e:                        # collected, so that one run shows every bad template
            crashed.append((pr["id"], repr(e)))
            continue
        assert r["params"] or r["errors"]
    assert not crashed


def test_flow_template_without_type_is_a_message():
    r = gen(optical_flow={"_preset": "holybro_pmw3901"})
    assert has(r["errors"], "Optical") or has(r["warnings"], "Optical")


# ---------------------------------------------------------------- drone type
TYPE = "dev_quad_10in"


def test_values_outside_the_usual_range_of_the_drone_type_warn():
    r = gen({"drone_type": TYPE}, propeller={"diameter_in": 30}, motor={"kv": 5000})
    assert has(r["warnings"], "Drone type: propeller", "30") and has(r["warnings"], "Drone type: motor KV", "5000")
    assert not has(gen(propeller={"diameter_in": 30})["warnings"], "Drone type")
    assert not has(gen({"drone_type": "no_such_type"})["warnings"], "Drone type")


@pytest.mark.parametrize("factor,warn", [(.84, True), (.86, False), (1.14, False), (1.16, True)])
def test_tolerance_of_the_usual_range(factor, warn):
    lo, hi = catalog.drone_type(TYPE)["typical"]["prop_in"]
    d = (lo if factor < 1 else hi) * factor
    assert has(gen({"drone_type": TYPE}, propeller={"diameter_in": d})["warnings"], "Drone type: propeller") is warn
