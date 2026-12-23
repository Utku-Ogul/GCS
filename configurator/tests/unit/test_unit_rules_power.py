"""Battery and power module rules: a wrong voltage means a failsafe that never triggers, or one that triggers in the air."""
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from test_unit_rules_builder import BASE, FC, VERSIONS, gen, has, ok

BAT = BASE["battery"][0]
CELL = {"lipo": (4.20, 3.30), "lipohv": (4.35, 3.30), "liion": (4.10, 2.80)}        # full, empty (data sheets / Mission Planner)


@pytest.mark.parametrize("chem", CELL)
@pytest.mark.parametrize("cells", range(1, 25))
def test_voltages_per_cell_count_and_chemistry(chem, cells):
    p = ok(battery=[dict(BAT, chemistry=chem, cells=cells)])
    full, empty = CELL[chem]
    assert p["MOT_BAT_VOLT_MAX"] == pytest.approx(full * cells, abs=.006)
    assert p["MOT_BAT_VOLT_MIN"] == pytest.approx(empty * cells, abs=.006)
    assert p["BATT_LOW_VOLT"] == pytest.approx((empty + .3) * cells, abs=.006)
    assert p["BATT_CRT_VOLT"] == pytest.approx((empty + .2) * cells, abs=.006)
    # order: empty < critical < low <= takeoff < full
    assert p["MOT_BAT_VOLT_MIN"] < p["BATT_CRT_VOLT"] < p["BATT_LOW_VOLT"] <= p["BATT_ARM_VOLT"] < p["MOT_BAT_VOLT_MAX"]


@pytest.mark.parametrize("cells,arm,low,crt", [(3, 11.0, 10.8, 10.5), (4, 14.7, 14.4, 14.0), (6, 22.1, 21.6, 21.0), (12, 44.3, 43.2, 42.0)])
def test_lipo_reference_values(cells, arm, low, crt):
    p = ok(battery=[dict(BAT, cells=cells)])
    assert (p["BATT_ARM_VOLT"], p["BATT_LOW_VOLT"], p["BATT_CRT_VOLT"]) == pytest.approx((arm, low, crt))


def test_lithium_ion_uses_its_own_lower_limits():
    lipo, ion = (ok(battery=[dict(BAT, chemistry=c, cells=6)]) for c in ("lipo", "liion"))
    assert ion["BATT_LOW_VOLT"] == pytest.approx(18.6) and lipo["BATT_LOW_VOLT"] - ion["BATT_LOW_VOLT"] == pytest.approx(3.0)


def test_cell_limits_of_the_user_replace_the_chemistry():
    p = ok(battery=[dict(BAT, cells=6, cell_min_v=3.4, cell_max_v=4.1)])
    assert p["MOT_BAT_VOLT_MAX"] == pytest.approx(24.6) and p["MOT_BAT_VOLT_MIN"] == pytest.approx(20.4)
    assert p["BATT_LOW_VOLT"] == pytest.approx(22.2) and p["BATT_CRT_VOLT"] == pytest.approx(21.6)


@pytest.mark.parametrize("mah", [100, 1300, 5000, 28000, 200000])
def test_capacity_is_in_mah_in_every_version(mah):
    for v in VERSIONS:
        assert ok(v=v, battery=[dict(BAT, capacity_mah=mah)])["BATT_CAPACITY"] == mah


@given(st.integers(2, 14), st.sampled_from(sorted(CELL)), st.floats(2.5, 3.7), st.floats(4.1, 4.5))
@settings(max_examples=60, deadline=None)
def test_order_holds_for_custom_cell_limits(cells, chem, lo, hi):
    p = ok(battery=[dict(BAT, chemistry=chem, cells=cells, cell_min_v=round(lo, 2), cell_max_v=round(hi, 2))])
    assert 0 < p["MOT_BAT_VOLT_MIN"] < p["BATT_CRT_VOLT"] < p["BATT_LOW_VOLT"] < p["BATT_ARM_VOLT"] <= p["MOT_BAT_VOLT_MAX"] + .11 * cells


@pytest.mark.parametrize("lo,hi", [(4.0, None), (3.95, 4.2), (4.0, 3.0), (3.6, 3.6)])
def test_impossible_cell_limits_are_refused(lo, hi):
    assert gen(battery=[dict(BAT, cell_min_v=lo, cell_max_v=hi)])["errors"]


@pytest.mark.parametrize("cells", [0, -4, 25, 4.7, 1e9])
def test_impossible_cell_count_is_refused(cells):
    assert gen(battery=[dict(BAT, cells=cells)])["errors"]


@pytest.mark.parametrize("mah", [0, -5000, float("nan"), float("inf")])
def test_impossible_capacity_is_refused(mah):
    assert gen(battery=[dict(BAT, capacity_mah=mah)])["errors"]


@pytest.mark.parametrize("cells", ["nan", "inf"])
def test_cell_count_that_is_no_number_is_refused(cells):
    assert gen(battery=[dict(BAT, cells=cells)])["errors"]


@pytest.mark.parametrize("cells", ["four", "4S", [4], {}])
def test_cell_count_of_the_wrong_type_is_a_message(cells):
    r = gen(battery=[dict(BAT, cells=cells)])
    assert has(r["errors"], "Battery") and r["params"] == []


@pytest.mark.parametrize("field", ["cells", "capacity_mah"])
@pytest.mark.parametrize("empty", [None, ""])
def test_required_battery_data(field, empty):
    r = gen(battery=[dict(BAT, **{field: empty})])
    assert has(r["errors"], "Battery", "is required") and r["params"] == []


def test_numbers_may_arrive_as_text():
    assert ok(battery=[dict(BAT, cells="4", capacity_mah="5000")]) == ok()


# ---------------------------------------------------------------- compatibility with ESC and motor
@pytest.mark.parametrize("part", ["esc", "motor"])
@pytest.mark.parametrize("limit,error", [(3, True), (4, False), (6, False), (None, False)])
def test_battery_above_the_limit_of_esc_or_motor_blocks(part, limit, error):
    r = gen(**{part: dict(BASE[part], cells_max=limit)})
    assert has(r["errors"], "supports up to", "4S") is error


@pytest.mark.parametrize("limit,warn", [(3, False), (4, False), (5, True)])
def test_battery_below_the_recommendation_of_the_motor_warns(limit, warn):
    r = gen(motor=dict(BASE["motor"], cells_min=limit))
    assert has(r["warnings"], "at least", "recommended") is warn and not r["errors"]


@pytest.mark.parametrize("limit,error", [(3, True), (4, False)])
def test_battery_above_the_limit_of_the_power_module_blocks(limit, error):
    r = gen(power_module=[{"monitor": 21, "max_cells": limit}])
    assert has(r["errors"], "module supports up to") is error


def test_each_module_is_compared_with_its_own_battery():
    bats = [dict(BAT, cells=4), dict(BAT, cells=12)]
    assert not gen(battery=bats, power_module=[{"monitor": 21, "max_cells": 6}, {"monitor": 21, "max_cells": 12}])["errors"]
    r = gen(battery=bats, power_module=[{"monitor": 21, "max_cells": 12}, {"monitor": 21, "max_cells": 6}])
    assert has(r["errors"], "#2", "6S", "12S")


# ---------------------------------------------------------------- power module
def pm(**kw):
    return [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0, "needs_calibration": False, **kw}]


def test_analog_module():
    p = ok(power_module=pm(volt_pin=8, curr_pin=4, amp_offset=.33))
    assert {k: p[k] for k in ("BATT_MONITOR", "BATT_VOLT_MULT", "BATT_AMP_PERVLT", "BATT_AMP_OFFSET", "BATT_VOLT_PIN", "BATT_CURR_PIN")} == {
        "BATT_MONITOR": 4, "BATT_VOLT_MULT": 18, "BATT_AMP_PERVLT": 36, "BATT_AMP_OFFSET": .33, "BATT_VOLT_PIN": 8, "BATT_CURR_PIN": 4}


def test_zero_offset_and_pin_zero_are_values_not_missing():
    p = ok(power_module=pm(amp_offset=0, volt_pin=0, curr_pin=0))
    assert p["BATT_AMP_OFFSET"] == 0 and p["BATT_VOLT_PIN"] == 0 and p["BATT_CURR_PIN"] == 0


def test_voltage_only_module_writes_nothing_about_current():
    p = ok(power_module=pm(monitor=3), flight_controller=dict(FC, batt_curr_pin=5, batt_volt_pin=6))
    assert p["BATT_MONITOR"] == 3 and p["BATT_VOLT_PIN"] == 6
    assert not {"BATT_AMP_PERVLT", "BATT_CURR_PIN", "BATT_AMP_OFFSET"} & p.keys()


def test_pins_come_from_the_board_unless_the_module_has_its_own():
    board = dict(FC, batt_volt_pin=16, batt_curr_pin=17)
    p = ok(power_module=pm(), flight_controller=board)
    assert (p["BATT_VOLT_PIN"], p["BATT_CURR_PIN"]) == (16, 17)
    p = ok(power_module=pm(volt_pin=2), flight_controller=board)
    assert (p["BATT_VOLT_PIN"], p["BATT_CURR_PIN"]) == (2, 17)


@pytest.mark.parametrize("missing,word", [("amp_per_volt", "AMP_PERVLT")])
def test_unknown_current_multiplier_is_told_and_not_invented(missing, word):
    r = gen(power_module=pm(**{missing: None}))
    assert has(r["warnings"], word) and not any(p["name"] == "BATT_AMP_PERVLT" for p in r["params"])


def test_voltage_multiplier_is_required():
    assert has(gen(power_module=pm(volt_mult=None))["errors"], "BATT_VOLT_MULT", "required")


def test_board_sensor_uses_the_multipliers_of_the_board():
    board = dict(FC, board_volt_mult=11.1, board_amp_pervlt=64)
    p = ok(power_module=[{"monitor": 4, "use_board_sensor": True}], flight_controller=board)
    assert p["BATT_VOLT_MULT"] == 11.1 and p["BATT_AMP_PERVLT"] == 64
    p = ok(power_module=[{"monitor": 3, "use_board_sensor": True}], flight_controller=board)
    assert p["BATT_VOLT_MULT"] == 11.1 and "BATT_AMP_PERVLT" not in p
    r = gen(power_module=[{"monitor": 4, "use_board_sensor": True}])
    assert has(r["warnings"], "built-in sensor multiplier is unknown") and not r["errors"]


@pytest.mark.parametrize("flag", [True, False])
def test_uncalibrated_module_warns(flag):
    assert has(gen(power_module=pm(needs_calibration=flag))["warnings"], "must be calibrated") is flag


@pytest.mark.parametrize("monitor", [7, 21])
def test_digital_monitors_need_no_multiplier(monitor):
    p = ok(power_module=[{"monitor": monitor}])
    assert p["BATT_MONITOR"] == monitor and not {"BATT_VOLT_MULT", "BATT_AMP_PERVLT", "BATT_VOLT_PIN"} & p.keys()
    assert p["BATT_LOW_VOLT"] == pytest.approx(14.4)


def test_can_monitor_starts_the_bus():
    p = ok(power_module=[{"monitor": 8, "can_port": 2, "serial_num": 3}])
    assert (p["BATT_MONITOR"], p["CAN_P2_DRIVER"], p["CAN_D1_PROTOCOL"], p["BATT_SERIAL_NUM"]) == (8, 1, 1, 3)
    assert has(gen(power_module=[{"monitor": 8}], flight_controller=dict(FC, can_ports=0))["errors"], "CAN1")


def test_i2c_address_fields():
    p = ok(power_module=[{"monitor": 21, "i2c_bus": 1, "i2c_addr": 69}])
    assert p["BATT_I2C_BUS"] == 1 and p["BATT_I2C_ADDR"] == 69


def test_esc_telemetry_monitor_needs_a_telemetry_source():
    assert has(gen(power_module=[{"monitor": 9}])["errors"], "ESC telemetry")
    esc = dict(BASE["esc"], serial_telem=True, telem_port="TELEM3")
    assert ok(power_module=[{"monitor": 9}], esc=esc)["BATT_MONITOR"] == 9
    assert ok(power_module=[{"monitor": 9}], esc=dict(BASE["esc"], bidir=True, edt=True))["BATT_MONITOR"] == 9


def test_rpm_only_telemetry_is_no_battery_monitor():
    r = gen(power_module=[{"monitor": 9}], esc=dict(BASE["esc"], bidir=True, edt=False))
    assert r["errors"] or r["critical"] or has(r["warnings"], "voltage")


def test_dronecan_esc_is_a_telemetry_source():
    assert ok(power_module=[{"monitor": 9}], esc={"protocol": "dronecan"})["BATT_MONITOR"] == 9


# ---------------------------------------------------------------- missing monitor, second battery
def test_no_monitor_is_critical_and_sets_no_failsafe():
    r = gen(power_module=[{"monitor": 0}])
    names = {p["name"] for p in r["params"]}
    assert has(r["critical"], "Battery", "failsafe does not work") and "BATT_MONITOR" in names
    assert not {"BATT_LOW_VOLT", "BATT_CRT_VOLT", "BATT_FS_LOW_ACT", "BATT_FS_CRT_ACT"} & names


def test_second_battery_has_its_own_parameters():
    bats = [BAT, dict(BAT, chemistry="liion", cells=6, capacity_mah=8400, low_mah=900)]
    p = ok(battery=bats, power_module=[{"monitor": 21}, {"monitor": 7}])
    assert p["BATT2_MONITOR"] == 7 and p["BATT2_CAPACITY"] == 8400 and p["BATT2_LOW_MAH"] == 900
    assert (p["BATT2_CRT_VOLT"], p["BATT2_LOW_VOLT"], p["BATT2_ARM_VOLT"]) == pytest.approx((18.0, 18.6, 19.1))
    assert p["MOT_BAT_VOLT_MAX"] == pytest.approx(16.8) and p["BATT_LOW_VOLT"] == pytest.approx(14.4)     # the motors follow battery 1


def test_unmonitored_second_battery_is_told():
    r = gen(battery=[BAT, BAT])
    assert has(r["warnings"], "2 batteries", "1 power modules") and not any(p["name"].startswith("BATT2") for p in r["params"])


def test_second_analog_module_needs_its_own_pin():
    two = pm() + pm()
    assert has(gen(battery=[BAT, BAT], power_module=two)["errors"], "#2", "voltage pin")
    two[1]["volt_pin"] = 13
    p = ok(battery=[BAT, BAT], power_module=two, flight_controller=dict(FC, batt_volt_pin=16, batt_curr_pin=17))
    assert p["BATT2_VOLT_PIN"] == 13 and p["BATT_VOLT_PIN"] == 16 and "BATT2_CURR_PIN" not in p


def test_three_batteries_are_refused():
    assert has(gen(battery=[BAT] * 3)["errors"], "at most 2")


# ---------------------------------------------------------------- can the battery deliver the current
@pytest.mark.parametrize("c,level", [(5, "critical"), (11, "critical"), (12, "warnings"), (19, "warnings"), (20, None), (50, None)])
def test_c_rating_against_the_motor_current(c, level):
    """4 motors x 25 A = 100 A; 5 Ah x C. Below 60 % the voltage collapses."""
    r = gen(battery=[dict(BAT, c_rating=c)], motor=dict(BASE["motor"], max_current_a=25))
    for lv in ("critical", "warnings"):
        assert has(r[lv], "Battery:", "100 A") is (lv == level), lv


# ---------------------------------------------------------------- can the power module carry the current
@pytest.mark.parametrize("rated,level", [(59, "critical"), (60, "warnings"), (99, "warnings"), (100, None), (200, None), (None, None)])
def test_power_module_against_the_motor_current(rated, level):
    """4 motors x 25 A = 100 A."""
    r = gen(power_module=[dict(pm()[0], max_current_a=rated)], motor=dict(BASE["motor"], max_current_a=25))
    for lv in ("critical", "warnings"):
        assert has(r[lv], "Power module: it carries", "100 A") is (lv == level), lv
    assert [a["step"] for a in r["alerts"] if "it carries" in a["msg"]] == (["power_module"] if level else [])


def test_two_batteries_share_the_current():
    motor = dict(BASE["motor"], max_current_a=25)
    two = [{"monitor": 21, "max_current_a": 60}, {"monitor": 7, "max_current_a": 60}]
    assert not has(gen(battery=[BAT, BAT], power_module=two, motor=motor)["warnings"], "it carries")
    assert has(gen(battery=[BAT], power_module=two, motor=motor)["warnings"], "it carries")          # the second one measures something else


# ---------------------------------------------------------------- failsafe of every monitored battery
@pytest.mark.parametrize("frame,low,crt", [({}, 2, 1), ({"frame": None, "vtol_frame": {"lift_layout": "quad_x"}}, 1, 4)])
def test_second_battery_has_the_same_failsafe(frame, low, crt):
    """ArduPilot does nothing by default (BATT2_FS_LOW_ACT = 0)."""
    p = ok({"failsafes": True}, battery=[BAT, BAT], power_module=[{"monitor": 21}, {"monitor": 7}], **frame)
    assert [p[f"BATT{n}_FS_{k}_ACT"] for n in ("", 2) for k in ("LOW", "CRT")] == [low, crt] * 2


@pytest.mark.parametrize("opts,bats,pms", [({"failsafes": False}, 2, [21, 7]), ({"failsafes": True}, 1, [21, 7]), ({"failsafes": True}, 2, [21, 0])])
def test_second_battery_without_failsafe(opts, bats, pms):
    p = ok(opts, battery=[BAT] * bats, power_module=[{"monitor": m} for m in pms])
    assert "BATT2_FS_LOW_ACT" not in p and ("BATT_FS_LOW_ACT" in p) is opts["failsafes"]


def test_action_chosen_for_the_second_battery_wins():
    assert ok({"failsafes": True}, battery=[BAT, dict(BAT, fs_low_act=1)], power_module=[{"monitor": 21}, {"monitor": 7}])["BATT2_FS_LOW_ACT"] == 1
