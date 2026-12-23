"""No-name parts: the numbers on the label must give the same build as the finished field values."""
import pytest

from app import catalog, partspec, rules, simulator
from tests.test_rules import build, gen, params


def one(cat, **raw):
    values, done, messages = partspec.derive(cat, raw)
    return values, {d["field"]: d["value"] for d in done}, messages


@pytest.mark.parametrize("chem,volts,cells", [("lipo", 7.4, 2), ("lipo", 11.1, 3), ("lipo", 14.8, 4), ("lipo", 22.2, 6), ("lipo", 44.4, 12),
                                              ("lipohv", 22.8, 6), ("lipohv", 15.2, 4), ("liion", 21.6, 6), ("liion", 22.2, 6), ("liion", 36, 10),
                                              ("lifepo4", 12.8, 4), ("lifepo4", 25.6, 8)])
def test_cells_from_nominal_voltage(chem, volts, cells):
    assert one("battery", chemistry=chem, nominal_v=volts)[1]["cells"] == cells


@pytest.mark.parametrize("volts", [25.2, 50.4, 16.8, 13])
def test_a_full_charge_voltage_is_not_taken_for_a_nominal_one(volts):
    _, done, messages = one("battery", chemistry="lipo", nominal_v=volts)
    assert "cells" not in done and messages


def test_battery_capacity_and_c_rating():
    assert one("battery", nominal_v=22.2, energy_wh=111)[1] == {"cells": 6, "capacity_mah": 5000}
    d = one("battery", chemistry="liion", cells=6, cell_mah=4200, parallel=3, max_discharge_a=63)[1]
    assert d == {"capacity_mah": 12600, "c_rating": 5}
    assert one("battery", cells=6, charge_v=26.7)[1]["cell_max_v"] == 4.45


@pytest.mark.parametrize("code,want", [("1045", (10, 4.5, None)), ("10x4.5", (10, 4.5, None)), ("5x4.3x3", (5, 4.3, 3)), ("51466", (5.1, 4.66, None)),
                                       ("51466-3", (5.1, 4.66, 3)), ("5045", (5, 4.5, None)), ("15*5,5", (15, 5.5, None)), ("9450", (9.4, 5, None)),
                                       ("5x4.3 3-blade", (5, 4.3, 3)), ("2055", None), ("abc", None), ("", None), ("999999999", None)])
def test_propeller_size_code(code, want):
    assert partspec.parse_prop_size(code) == want


@pytest.mark.parametrize("text,mult", [("1K:20K", 21), ("10k/1k", 11), ("1 k : 10 k", 11), ("0:5", None), ("x", None)])
def test_divider(text, mult):
    got = partspec.parse_divider(text)
    assert got is None if mult is None else got == pytest.approx(mult)


def test_motor_esc_and_sensors():
    assert one("motor", winding="9N12P", poles=14)[1]["poles"] == 12          # 14 is only the default of the form
    assert one("motor", noload_rpm=11100, noload_v=11.1, max_power_w=444, power_v=14.8)[1] == {"kv": 1000, "max_current_a": 30}
    assert one("esc", total_current_a=200, channels=4, input_v_max=26)[1] == {"max_current_a": 50, "cells_max": 6}
    assert one("power_module", mv_per_a=40)[1]["amp_per_volt"] == 25
    assert one("power_module", bf_current_scale=400, bf_vbat_scale=110)[1] == {"amp_per_volt": 25, "volt_mult": 11}
    assert one("power_module", bf_vbat_scale=1100)[1]["volt_mult"] == 11
    assert one("power_module", volt_mult=18, shown_v=16, real_v=16.8)[1]["volt_mult"] == pytest.approx(18.9)
    assert one("frame", arm_mm=225)[1]["wheelbase_mm"] == 450
    assert one("frame", frame_class=2, side_mm=275)[1]["wheelbase_mm"] == 550
    assert one("gps", chip="um982")[1]["gps_type"] == 25
    assert one("rangefinder", rng_type=1, max_m=33, analog_v_max=3.3)[1]["scaling"] == 10


def test_typed_value_wins_and_the_difference_is_reported():
    values, done, messages = one("motor", kv=920, noload_rpm=11100, noload_v=11.1)
    assert values["kv"] == 920 and not done and len(messages) == 1


def test_values_outside_the_field_range_are_not_used():
    values, done, messages = one("motor", noload_rpm=200000, noload_v=1)
    assert "kv" not in done and messages


@pytest.mark.parametrize("bad", ["x", [1], {}, True, "nan", "inf", -5, 0, 1e400])
def test_bad_helper_values_do_no_harm(bad):
    for cat in partspec.RULES:
        helpers = {f["id"]: bad for f in catalog.category(cat)["fields"] if f.get("helper")}
        partspec.derive(cat, helpers)


def test_whole_no_name_build():
    """Nothing but label values: the build has no error and gives the parameters of the same parts typed as fields."""
    label = build(motor={"noload_rpm": 11040, "noload_v": 12, "winding": "12N14P"}, propeller={"size_code": "1045"},
                  battery=[{"nominal_v": 14.8, "energy_wh": 74}])
    typed = build(motor={"kv": 920, "poles": 14}, propeller={"diameter_in": 10, "pitch_in": 4.5},
                  battery=[{"cells": 4, "capacity_mah": 5000}])
    a, b = gen(label), gen(typed)
    assert not a["errors"], a["errors"]
    assert params(a) == params(b)
    assert {(d["cat"], d["field"]) for d in a["derived"]} >= {("motor", "kv"), ("propeller", "diameter_in"), ("battery", "cells")}
    assert not b["derived"]
    assert simulator.make_plan(label)[0].physics == simulator.make_plan(typed)[0].physics


def test_thrust_gives_the_hover_start_value_and_the_reserve_check():
    frame = {"frame_class": 1, "frame_type": 1, "auw_g": 1500}
    motor = {"kv": 920, "poles": 14}
    assert params(gen(build(frame=frame, motor=motor), {"initial_tune": True}))["MOT_THST_HOVER"] == pytest.approx(0.2)
    r = gen(build(frame=frame, motor={**motor, "max_thrust_g": 900}), {"initial_tune": True})
    assert params(r)["MOT_THST_HOVER"] == pytest.approx(0.333)
    weak = gen(build(frame=frame, motor={**motor, "max_thrust_g": 400}))
    assert any("takeoff weight" in c for c in weak["critical"])


def test_new_protocols():
    motor = {"kv": 920, "poles": 14}
    assert params(gen(build(motor=motor, esc={"protocol": "oneshot"})))["MOT_PWM_TYPE"] == 1
    assert params(gen(build(motor=motor, esc={"protocol": "brushed"})))["MOT_PWM_TYPE"] == 3
    r = gen(build(motor=motor, esc={"protocol": "dshot300", "firmware": "unknown", "reversed": "1"}))
    assert params(r)["SERVO_DSHOT_ESC"] == 0 and "SERVO_BLH_RVMASK" not in params(r)
    assert rules.CAN_RANGEFINDERS[44] == 14


# ------------------------------------------------------------- the large lists
def _extended():
    for c in catalog.load_catalog()["categories"]:
        for p in c["presets"]:
            if p.get("extended"):
                yield c, p


def test_ids_are_unique_and_every_entry_has_a_source():
    for path in (catalog.CATALOG_DIR / "extended").glob("*.yaml"):
        ids = [p["id"] for p in catalog._load_yaml(path)["presets"]]
        assert len(ids) == len(set(ids)), path.name
    for c, p in _extended():
        assert p["sources"] and all(s.startswith("https://") for s in p["sources"]), (c["id"], p["id"])


def test_numbers_are_inside_the_field_range():
    for c, p in _extended():
        for f in c["fields"]:
            v = p["values"].get(f["id"])
            if f["type"] == "number" and v is not None:
                assert f.get("min", v) <= v <= f.get("max", v), (c["id"], p["id"], f["id"], v)


def test_missing_required_values_are_marked():
    for c, p in _extended():
        seen = {f["id"]: p["values"].get(f["id"], f.get("default")) for f in c["fields"]}
        for f in c["fields"]:
            if f.get("required") and seen[f["id"]] is None and catalog._visible(f, seen):
                assert f["id"] in p.get("need_input", []), (c["id"], p["id"], f["id"])
