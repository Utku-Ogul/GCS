"""Frame, motor outputs, ESC protocol, initial tune and custom frame script."""
import math
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import catalog, rules, versions
from test_unit_rules_builder import BASE, FC, VERSIONS, gen, has, ok, values

BIDIR = {"protocol": "dshot600", "firmware": "blheli32", "bidir": True}
# (class, motor -> output) from the ArduCopter motor order; Tri uses motors 1, 2, 4 and the tail servo on output 7
OUTPUTS = {1: range(1, 5), 2: range(1, 7), 3: range(1, 9), 4: range(1, 9), 5: range(1, 7), 12: range(1, 13), 14: range(1, 11)}
MOTOR_FN = [33, 34, 35, 36, 37, 38, 39, 40, 82, 83, 84, 85]


def functions(p) -> dict[int, int]:
    return {int(m[1]): int(v) for k, v in p.items() if (m := re.fullmatch(r"SERVO(\d+)_FUNCTION", k))}


def mask(outs) -> int:
    return sum(1 << (o - 1) for o in outs)


# ---------------------------------------------------------------- outputs
@pytest.mark.parametrize("cls", OUTPUTS)
@pytest.mark.parametrize("start", [1, 5, 9])
def test_motor_outputs_of_every_frame_class(cls, start):
    r = gen(frame={"frame_class": cls, "frame_type": 1, "motor_output_start": start})
    p = values(r)
    assert not r["errors"] and p["FRAME_CLASS"] == cls and p["FRAME_TYPE"] == 1
    assert functions(p) == {o + start - 1: MOTOR_FN[o - 1] for o in OUTPUTS[cls]}
    assert has(r["warnings"], "Motors start at output") is (start != 1)


def test_motor_functions_are_those_of_ardupilot():
    names = versions.metadata("4.7")["SERVO1_FUNCTION"]["v"]
    assert [names[str(f)] for f in rules.MOTOR_FUNC] == [f"Motor{i}" for i in range(1, 13)]


@pytest.mark.parametrize("start", [1, 9])
def test_tricopter_has_motors_1_2_4_and_a_tail_servo(start):
    p = ok(frame={"frame_class": 7, "motor_output_start": start})
    assert functions(p) == {start: 33, start + 1: 34, start + 3: 36, start + 6: 39}


def test_tricopter_with_can_escs_commands_the_rear_motor():
    p = ok(frame={"frame_class": 7}, esc={"protocol": "dronecan"})
    assert int(p["CAN_D1_UC_ESC_BM"]) & mask([1, 2, 4]) == mask([1, 2, 4])


def test_tricopter_bidirectional_dshot_covers_the_rear_motor():
    assert ok(frame={"frame_class": 7}, esc=BIDIR)["SERVO_BLH_BDMASK"] == mask([1, 2, 4])


def test_tricopter_reversed_rear_motor():
    assert ok(frame={"frame_class": 7}, esc=dict(BIDIR, reversed="3"))["SERVO_BLH_RVMASK"] == mask([4])


@pytest.mark.parametrize("start", [30, 40])
def test_outputs_that_do_not_exist_are_refused(start):
    assert gen(frame={"frame_class": 1, "motor_output_start": start}, esc={"protocol": "pwm"})["errors"]


@pytest.mark.parametrize("start", [0, -3])
def test_first_output_below_one_is_refused(start):
    assert gen(frame={"frame_class": 1, "motor_output_start": start})["errors"]


# ---------------------------------------------------------------- ESC protocol
@pytest.mark.parametrize("proto,number,name", [("pwm", 0, "Normal"), ("oneshot125", 2, "OneShot125"), ("dshot150", 4, "DShot150"),
                                               ("dshot300", 5, "DShot300"), ("dshot600", 6, "DShot600")])
@pytest.mark.parametrize("v", VERSIONS)
def test_pwm_type(proto, number, name, v):
    assert versions.metadata(v)["MOT_PWM_TYPE"]["v"][str(number)] == name
    r = gen(v=v, esc={"protocol": proto})
    assert values(r)["MOT_PWM_TYPE"] == number
    assert has(r["notes"], "calibration") is (proto in ("pwm", "oneshot125"))        # digital protocols need none


@pytest.mark.parametrize("proto", ["pwm", "oneshot125"])
def test_pulse_limits_only_for_analog_escs(proto):
    p = ok(esc={"protocol": proto, "pwm_min": 1050, "pwm_max": 1950})
    assert p["MOT_PWM_MIN"] == 1050 and p["MOT_PWM_MAX"] == 1950
    p = ok(esc={"protocol": proto, "pwm_min": 0, "pwm_max": 0})             # 0 = keep the default
    assert not {"MOT_PWM_MIN", "MOT_PWM_MAX"} & p.keys()
    p = ok(esc={"protocol": "dshot300", "pwm_min": 1050, "pwm_max": 1950})
    assert not {"MOT_PWM_MIN", "MOT_PWM_MAX"} & p.keys()


@pytest.mark.parametrize("fw,edt,number", [("blheli32", False, 1), ("blheli_s", False, 2), ("blheli32", True, 3), ("blheli_s", True, 4)])
def test_dshot_esc_type(fw, edt, number):
    """The type decides which command reverses a motor."""
    assert ok(esc={"protocol": "dshot600", "firmware": fw, "edt": edt})["SERVO_DSHOT_ESC"] == number


@pytest.mark.parametrize("iomcu,start,cls,expected", [(True, 1, 1, True), (True, 5, 1, True), (True, 6, 1, False), (True, 9, 1, False), (True, 1, 3, True),
                                                     (True, 1, 14, False), (False, 1, 1, False)])
def test_dshot_on_the_io_processor(iomcu, start, cls, expected):
    r = gen(flight_controller=dict(FC, iomcu=iomcu), frame={"frame_class": cls, "motor_output_start": start}, esc=BIDIR)
    assert (values(r).get("BRD_IO_DSHOT") == 1) is expected
    assert has(r["warnings"], "Bidirectional DShot is not supported on the MAIN") is expected


@pytest.mark.parametrize("cls,start", [(1, 1), (1, 9), (2, 1), (3, 1), (3, 9), (14, 1), (12, 1)])
def test_bidirectional_mask_covers_exactly_the_motor_outputs(cls, start):
    p = ok(frame={"frame_class": cls, "motor_output_start": start}, esc=BIDIR)
    assert int(p["SERVO_BLH_BDMASK"]) == mask(functions(p))


@pytest.mark.parametrize("text,motors", [("1", [1]), ("2,4", [2, 4]), ("2 4", [2, 4]), (" 1 , 3 ", [1, 3]), ("4,3,2,1", [1, 2, 3, 4])])
@pytest.mark.parametrize("start", [1, 9])
def test_reversed_motors(text, motors, start):
    p = ok(frame={"frame_class": 1, "motor_output_start": start}, esc=dict(BASE["esc"], reversed=text))
    assert p["SERVO_BLH_RVMASK"] == mask(m + start - 1 for m in motors)


@pytest.mark.parametrize("text", ["0", "5", "1,2,9"])
def test_reversing_a_motor_that_does_not_exist_is_an_error(text):
    r = gen(esc=dict(BASE["esc"], reversed=text))
    assert has(r["errors"], "invalid reversed motor") and "SERVO_BLH_RVMASK" not in values(r)


def test_no_reversed_motor_writes_no_mask():
    assert "SERVO_BLH_RVMASK" not in ok()


@pytest.mark.parametrize("text,motors", [("1,1", [1]), ("2,4,2", [2, 4])])
def test_a_motor_typed_twice_is_still_the_same_motor(text, motors):
    assert ok(esc=dict(BASE["esc"], reversed=text))["SERVO_BLH_RVMASK"] == mask(motors)


@pytest.mark.parametrize("text", ["1-4", "M2", "2;4", "2,x"])
def test_unreadable_reversed_list_is_an_error(text):
    assert gen(esc=dict(BASE["esc"], reversed=text))["errors"]


# ---------------------------------------------------------------- RPM telemetry and notch
def test_rpm_sources_enable_the_notch():
    for esc in (BIDIR, dict(BASE["esc"], serial_telem=True, telem_port="TELEM3"), {"protocol": "dronecan"}):
        p = ok(esc=esc)
        assert (p["INS_HNTCH_ENABLE"], p["INS_HNTCH_MODE"], p["INS_HNTCH_REF"], p["INS_HNTCH_OPTS"]) == (1, 3, 1, 2), esc
    assert not any(k.startswith("INS_HNTCH") for k in ok())           # without RPM the notch would follow nothing


def test_serial_telemetry():
    p = ok(esc=dict(BASE["esc"], serial_telem=True, telem_port="TELEM3"))
    assert p["SERIAL5_PROTOCOL"] == 16 and p["SERVO_BLH_AUTO"] == 1 and p["SERVO_BLH_TRATE"] == 10 and p["SERVO_BLH_POLES"] == 14
    assert "SERVO_BLH_BDMASK" not in p
    assert ok(esc=dict(BASE["esc"], serial_telem=True, telem_port="TELEM3", telem_rate=50))["SERVO_BLH_TRATE"] == 50
    assert has(gen(esc=dict(BASE["esc"], serial_telem=True))["errors"], "ESC", "select a serial port")


@pytest.mark.parametrize("poles", [2, 12, 14, 28, 42])
def test_pole_count(poles):
    assert ok(esc=BIDIR, motor={"kv": 880, "poles": poles})["SERVO_BLH_POLES"] == poles


def test_unknown_pole_count_blocks_rpm_telemetry_only():
    """The data sheet of this motor does not give the poles; a guessed 14 would put the notch on the wrong frequency."""
    motor = {"kv": 920, "_preset": "holybro_2216_kv920"}
    r = gen(esc=BIDIR, motor=motor)
    assert has(r["errors"], "magnet poles") and "INS_HNTCH_ENABLE" not in values(r)
    assert not gen(motor=motor)["errors"]


# ---------------------------------------------------------------- DroneCAN ESC
@pytest.mark.parametrize("cls,n", [(1, 4), (2, 6), (3, 8), (5, 6), (12, 12)])
@pytest.mark.parametrize("port", [1, 2])
def test_can_esc_mask(cls, n, port):
    p = ok(frame={"frame_class": cls}, esc={"protocol": "dronecan", "can_port": port})
    assert p["CAN_D1_UC_ESC_BM"] == 2 ** n - 1 and p[f"CAN_P{port}_DRIVER"] == 1 and p["CAN_D1_PROTOCOL"] == 1
    assert not functions(p) and "MOT_PWM_TYPE" not in p and "CAN_D1_UC_OPTION" not in p


def test_hobbywing_can_option():
    r = gen(esc={"protocol": "dronecan", "hobbywing_can": True})
    p = next(x for x in r["params"] if x["name"] == "CAN_D1_UC_OPTION")
    assert p["value"] == 128 == p["bits"] and p["base"] == 0
    assert "7" in versions.metadata("4.7")["CAN_D1_UC_OPTION"]["b"]


def test_can_esc_needs_a_can_port():
    assert has(gen(esc={"protocol": "dronecan", "can_port": 2}, flight_controller=dict(FC, can_ports=1))["errors"], "ESC", "CAN2")


# ---------------------------------------------------------------- initial tune
@pytest.mark.parametrize("d,gyro,expo", [(5, 80, .55), (10, 40, .65), (20, 20, .75), (30, 20, .75)])
def test_table_points_of_the_wiki(d, gyro, expo):
    assert rules.initial_tune_values(d)[2:] == (gyro, expo)


@pytest.mark.parametrize("d,acc_p,acc_y", [(10, 1100, 270), (15, 800, 225), (20, 500, 180), (25, 350, 135), (30, 200, 90), (40, 200, 80), (60, 200, 80)])
def test_acceleration_limits(d, acc_p, acc_y):
    assert rules.initial_tune_values(d)[:2] == (acc_p, acc_y)


def test_bigger_propellers_are_never_tuned_more_aggressively():
    rows = [rules.initial_tune_values(d / 10) for d in range(20, 601)]
    for a, c in zip(rows, rows[1:]):
        assert c[0] <= a[0] and c[1] <= a[1] and c[2] <= a[2] and c[3] >= a[3]


@given(st.floats(2, 60))
@settings(max_examples=100, deadline=None)
def test_tune_values_stay_inside_safe_limits(d):
    acc_p, acc_y, gyro, expo = rules.initial_tune_values(d)
    assert 200 <= acc_p <= 1800 and 80 <= acc_y <= 360 and 20 <= gyro <= 100 and .2 <= expo <= .75
    assert float(gyro).is_integer()


@pytest.mark.parametrize("d", [2, 5, 7, 10, 15, 20, 30, 60])
@pytest.mark.parametrize("v", VERSIONS)
def test_filters_follow_the_gyro_filter(d, v):
    p = ok(v=v, propeller={"diameter_in": d})
    half = max(10, p["INS_GYRO_FILTER"] / 2)
    for axis in ("PIT", "RLL"):
        assert p[f"ATC_RAT_{axis}_FLTD"] == p[f"ATC_RAT_{axis}_FLTT"] == half and p[f"ATC_RAT_{axis}_FLTE"] == 0
    assert p["ATC_RAT_YAW_FLTT"] == half and p["ATC_RAT_YAW_FLTD"] == 0 and p["ATC_RAT_YAW_FLTE"] == 2
    assert p["INS_ACCEL_FILTER"] == 10 and p["ATC_THR_MIX_MAN"] == .1 and p["MOT_THST_HOVER"] == .2


@pytest.mark.parametrize("v,names,unit", [("4.5", "ATC_ACCEL_{}_MAX", 100), ("4.6", "ATC_ACCEL_{}_MAX", 100), ("4.7", "ATC_ACC_{}_MAX", 1)])
def test_acceleration_unit_per_firmware(v, names, unit):
    """centidegrees before 4.7, degrees since: a mistake is a factor of 100."""
    p = ok(v=v)
    assert (p[names.format("P")], p[names.format("R")], p[names.format("Y")]) == (1100 * unit, 1100 * unit, 270 * unit)
    assert p["ACRO_Y_RATE"] == 135


def test_initial_tune_can_be_switched_off():
    p = ok({"initial_tune": False})
    assert not {"INS_GYRO_FILTER", "ATC_ACC_P_MAX", "MOT_THST_EXPO", "ATC_RAT_PIT_FLTD"} & p.keys()
    assert p["MOT_BAT_VOLT_MAX"] == pytest.approx(16.8)


@pytest.mark.parametrize("proto", ["pwm", "oneshot125"])
def test_tmotor_curve_belongs_to_the_esc(proto):
    """Mission Planner asks for it as "Using T-Motor Flame ESC?"."""
    p = ok(esc={"protocol": proto, "tmotor_curve": True}, propeller={"diameter_in": 28})
    assert (p["MOT_THST_EXPO"], p["MOT_PWM_MIN"], p["MOT_PWM_MAX"]) == (.2, 1100, 1940)
    p = ok(esc={"protocol": proto, "tmotor_curve": True, "pwm_min": 1050, "pwm_max": 1950})
    assert (p["MOT_THST_EXPO"], p["MOT_PWM_MIN"], p["MOT_PWM_MAX"]) == (.2, 1050, 1950)


@pytest.mark.parametrize("esc", [{"protocol": "pwm"}, {"protocol": "dshot600", "tmotor_curve": True}])
def test_a_tmotor_motor_alone_changes_nothing(esc):
    p = ok(motor={"kv": 100, "tmotor_curve": True}, esc=esc, propeller={"diameter_in": 28})        # as in builds saved by older versions
    assert p["MOT_THST_EXPO"] == .75 and "MOT_PWM_MIN" not in p


def test_tmotor_presets():
    esc = {p["id"]: p["values"] for p in catalog.category("esc")["presets"]}
    assert {i for i, v in esc.items() if v.get("tmotor_curve")} == {"tmotor_alpha_60a_12s", "tmotor_flame_60a_12s", "tmotor_flame_80a_12s_v2"}
    assert not any("tmotor_curve" in p["values"] for p in catalog.category("motor")["presets"])


# ---------------------------------------------------------------- outputs of the flight controller
def board(n, **kw):
    return {**FC, "motor_outputs": n, **kw}


@pytest.mark.parametrize("frame,n,missing", [({"frame_class": 3}, 4, "5, 6, 7, 8"), ({"frame_class": 1, "motor_output_start": 14}, 16, "17"), ({"frame_class": 7}, 6, "7")])
def test_more_outputs_than_the_board_has(frame, n, missing):
    r = gen(frame=frame, flight_controller=board(n))
    assert has(r["critical"], f"uses output {missing} ") and [a["step"] for a in r["alerts"] if "uses output" in a["msg"]] == ["flight_controller"]


@pytest.mark.parametrize("frame,n,esc", [({"frame_class": 3}, 8, {}), ({"frame_class": 3}, None, {}), ({"frame_class": 3}, 4, {"protocol": "dronecan"})])
def test_enough_outputs_unknown_board_or_can_escs(frame, n, esc):
    r = gen(frame=frame, flight_controller=board(n), **({"esc": esc} if esc else {}))
    assert r["errors"] == [] and not has(r["critical"], "uses output")


def test_custom_parameters_count_for_the_outputs():
    r = gen(frame={"frame_class": 7, "_overrides": "SERVO4_FUNCTION=39\nSERVO7_FUNCTION=0"}, flight_controller=board(4))
    assert not has(r["critical"], "uses output")
    assert has(gen(frame={"frame_class": 1, "_overrides": "SERVO9_FUNCTION=70"}, flight_controller=board(8))["critical"], "uses output 9 ")


def test_measured_thrust_curve_beats_the_formula():
    assert ok(motor={"kv": 880, "thst_expo": .42})["MOT_THST_EXPO"] == .42


@pytest.mark.parametrize("d", [0, -5])
def test_impossible_diameter_is_a_message(d):
    assert gen(propeller={"diameter_in": d})["errors"]


@pytest.mark.parametrize("d", ["nan", 254, 0.5])
def test_diameter_outside_the_schema_is_refused(d):
    assert gen(propeller={"diameter_in": d})["errors"]


# ---------------------------------------------------------------- interpolation helpers
@pytest.mark.parametrize("x,y", [(0, 0), (5, 50), (10, 100), (15, 75), (20, 50), (99, 50)])
def test_interpolation_and_upper_clamp(x, y):
    assert rules._interp(x, [(20, 50), (0, 0), (10, 100)]) == pytest.approx(y)


# ---------------------------------------------------------------- custom frame
def custom(motors, **kw):
    return {"frame_class": 15, "motors": motors, **kw}


def ring(n, **kw):
    return [{"angle": 360 / n * i, "dir": "cw" if i % 2 else "ccw", "dist": 200, **kw} for i in range(n)]


def raw_motors(lua) -> list[tuple[float, ...]]:
    return [tuple(float(x) for x in m.split(",")) for m in re.findall(r"^MotorsMatrix:add_motor_raw\(([^)]*)\)", lua, re.M)]


def lua_of(motors, **kw) -> str:
    r = gen(frame=custom(motors, **kw))
    assert not r["errors"] and [f["name"] for f in r["files"]] == ["APM/scripts/gcs_frame.lua"]
    return r["files"][0]["content"]


@pytest.mark.parametrize("angle,roll,pitch", [(0, 0, 1), (90, -1, 0), (180, 0, -1), (270, 1, 0), (-90, 1, 0), (45, -.7071, .7071), (135, -.7071, -.7071),
                                              (225, .7071, -.7071), (315, .7071, .7071)])
def test_signs_of_the_motor_factors(angle, roll, pitch):
    """AP_MotorsMatrix: a motor on the right has a negative roll factor, one at the front a positive pitch factor."""
    lua = lua_of([{"angle": angle, "dist": 1, "dir": "ccw"}, {"angle": 0, "dist": 1, "dir": "cw"}, {"angle": 180, "dist": 1, "dir": "cw"}])
    assert raw_motors(lua)[0] == pytest.approx((0, roll, pitch, 1, 1), abs=1e-4)


def test_yaw_factor_and_order():
    rows = raw_motors(lua_of(ring(6)))
    assert [r[0] for r in rows] == list(range(6)) and [r[4] for r in rows] == list(range(1, 7))
    assert [r[3] for r in rows] == [1, -1, 1, -1, 1, -1]                    # CCW +1, CW -1


def test_distance_scales_roll_and_pitch_only():
    rows = raw_motors(lua_of([{"angle": 0, "dist": 2, "dir": "cw"}, {"angle": 90, "dist": .5, "dir": "cw"}, {"angle": 180, "dist": 1, "dir": "ccw"}]))
    assert rows[0][1:4] == (0, 2, -1) and rows[1][1:4] == (-.5, 0, -1)


def test_throttle_factor_only_where_it_differs():
    m = ring(4)
    m[2]["throttle"] = .8
    lua = lua_of(m)
    assert re.findall(r"set_throttle_factor\((.*)\)", lua) == ["2, 0.8"] and "MotorsMatrix:init(4)" in lua


@pytest.mark.parametrize("n,fine", [(0, False), (1, False), (2, False), (3, True), (4, True), (12, True), (13, False)])
def test_number_of_motors_of_a_custom_frame(n, fine):
    r = gen(frame=custom(ring(n)), esc={"protocol": "pwm"})
    assert (not r["errors"]) is fine
    if fine:
        p = values(r)
        assert sorted(functions(p)) == list(range(1, n + 1)) and p["SCR_ENABLE"] == 1 and p["FRAME_CLASS"] == 15 and "FRAME_TYPE" not in p
    else:
        assert has(r["errors"], "Custom frame") and not r["files"]


def test_unbalanced_directions_warn():
    assert not has(gen(frame=custom(ring(4)))["warnings"], "yaw torque")
    assert has(gen(frame=custom(ring(5)))["warnings"], "2 CW / 3 CCW")


@pytest.mark.parametrize("bad", [{"dir": "left"}, {"angle": "north"}, {"dist": "x"}])
def test_bad_motor_row_is_a_message(bad):
    r = gen(frame=custom([{"angle": 0, "dir": "cw", **bad}] + ring(3)))
    assert has(r["errors"], "Frame") and not r["params"]


def test_quotes_in_the_frame_name_cannot_end_the_lua_string():
    lua = lua_of(ring(4), custom_name='a") os.exit() --"')
    assert lua.rstrip().splitlines()[-1].count('"') == 2


@pytest.mark.parametrize("name", ["C:\\", "two\nlines"])
def test_special_characters_in_the_frame_name(name):
    lines = lua_of(ring(4), custom_name=name).splitlines()
    assert all(not ln or ln.startswith(("--", "MotorsMatrix:", "assert(", "motors:")) for ln in lines)
    assert re.fullmatch(r'motors:set_frame_string\("(?:[^"\\]|\\.)*"\)', lines[-1])


def test_motor_in_the_centre_has_no_roll_or_pitch_factor():
    r = gen(frame=custom([{"angle": 0, "dist": 0, "dir": "cw"}] + ring(4)))
    assert r["errors"] or raw_motors(r["files"][0]["content"])[0][1:3] == (0, 0)


def test_empty_motor_table_with_dshot_is_a_message():
    assert has(gen(frame=custom([]), flight_controller=dict(FC, iomcu=True))["errors"], "at least 3")


# ---------------------------------------------------------------- distance between the propellers
@pytest.mark.parametrize("cls,arms", [(1, 4), (2, 6), (3, 8), (4, 4), (5, 3), (7, 3), (12, 6), (14, 10)])
def test_propeller_clearance_per_frame(cls, arms):
    spacing_in = 600 * math.sin(math.pi / arms) / 25.4
    for d, crit, warn in ((spacing_in * 1.02, True, False), (spacing_in * .96, False, True), (spacing_in * .9, False, False)):
        r = gen(frame={"frame_class": cls, "frame_type": 1, "wheelbase_mm": 600}, propeller={"diameter_in": d})
        assert has(r["critical"], "hit each other") is crit and has(r["warnings"], "very little clearance") is warn, d


@pytest.mark.parametrize("typ", [2, 3, 4, 5, 15, 19])
def test_no_clearance_claim_for_asymmetric_frames(typ):
    r = gen(frame={"frame_class": 1, "frame_type": typ, "wheelbase_mm": 300}, propeller={"diameter_in": 12})
    assert not has(r["critical"], "Propeller")


def test_clearance_of_a_custom_frame_in_mm():
    r = gen(frame=custom(ring(4)), propeller={"diameter_in": 11.5})        # 200 mm arms -> 283 mm = 11.1 inch
    assert has(r["critical"], "hit each other", "283")
    assert not has(gen(frame=custom(ring(4)), propeller={"diameter_in": 9})["critical"], "Propeller")


@pytest.mark.parametrize("wheelbase,inch,crit", [(450, 10, False), (450, 13, True), (900, 13, False)])
def test_the_wheelbase_gives_the_size_of_relative_distances(wheelbase, inch, crit):
    r = gen(frame={"frame_class": 15, "wheelbase_mm": wheelbase}, propeller={"diameter_in": inch})     # 450 mm: 318 mm between motors
    assert has(r["critical"], "hit each other") is crit


def test_relative_distances_are_not_millimetres():
    assert not has(gen(frame={"frame_class": 15})["critical"], "hit each other")


@pytest.mark.parametrize("esc_a,level", [(29, "critical"), (30, "warnings"), (34, "warnings"), (35, None)])
def test_esc_current_margin(esc_a, level):
    r = gen(esc=dict(BASE["esc"], max_current_a=esc_a), motor=dict(BASE["motor"], max_current_a=30))
    for lv in ("critical", "warnings"):
        assert has(r[lv], "ESC:", "30 A") is (lv == level)
