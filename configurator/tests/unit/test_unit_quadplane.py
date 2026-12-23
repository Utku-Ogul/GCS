"""app/quadplane.py: outputs, tilt masks and failsafe numbers of ArduPlane, which differ from ArduCopter."""
import itertools

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import catalog, quadplane, versions
from test_unit_rules_builder import BASE, FC, VERSIONS, gen, has, values
from test_unit_rules_motors import functions, mask

NAMES = versions.metadata("4.7", "plane")["SERVO1_FUNCTION"]["v"]
TEL = [{"port": "TELEM1"}]


def plane(opts=None, v="4.7", over=None, **air):
    return gen(opts, v, **{"frame": None, "vtol_frame": air or {"lift_layout": "quad_x"}, **(over or {})})


def fine(*a, **kw) -> dict:
    r = plane(*a, **kw)
    assert r["errors"] == []
    return values(r)


def named(p) -> dict[int, str]:
    return {o: NAMES[str(f)] for o, f in functions(p).items() if f}


# ---------------------------------------------------------------- parameter names
@pytest.mark.parametrize("name,expected", [
    ("MOT_PWM_TYPE", "Q_M_PWM_TYPE"), ("ATC_RAT_PIT_FLTD", "Q_A_RAT_PIT_FLTD"), ("FRAME_CLASS", "Q_FRAME_CLASS"), ("FRAME_TYPE", "Q_FRAME_TYPE"),
    ("RC_SPEED", "Q_RC_SPEED"), ("FS_GCS_ENABLE", "FS_GCS_ENABL"), ("FS_THR_VALUE", "THR_FS_VALUE"), ("MOT_SAFE_DISARM", None), ("ACRO_Y_RATE", None),
    ("FS_OPTIONS", None), ("INS_GYRO_FILTER", "INS_GYRO_FILTER"), ("SERVO1_FUNCTION", "SERVO1_FUNCTION"), ("XMOT_A", "XMOT_A")])
def test_names(name, expected):
    assert quadplane.plane_param(name, 5) == (expected, 5)


@pytest.mark.parametrize("copter,plane_value", [(0, 0), (1, 1), (3, 1), (4, 1), (5, 1), (7, 1)])
def test_rc_failsafe_is_only_on_or_off(copter, plane_value):
    """THR_FAILSAFE=2 means 'enabled, no failsafe': a copter number may never be copied."""
    assert quadplane.plane_param("FS_THR_ENABLE", copter) == ("THR_FAILSAFE", plane_value)


@pytest.mark.parametrize("v", VERSIONS)
def test_renamed_parameters_exist_in_arduplane(v):
    meta = versions.metadata(v, "plane")
    for new in [n for n in quadplane.RENAMED.values() if n] + ["THR_FAILSAFE"]:
        assert new in meta


@pytest.mark.parametrize("protocol,on", [(1, True), (2, True), (10, False), (4, False)])
def test_the_gcs_failsafe_needs_mavlink_telemetry(protocol, on):
    """FrSky telemetry only: once a ground station was heard over USB, the failsafe would act when it is gone."""
    assert ("FS_GCS_ENABL" in fine({"failsafes": True}, over={"telemetry": [{"port": "TELEM1", "protocol": protocol}]})) is on


@pytest.mark.parametrize("how,want", [("separate", 2.5), ("tilt_front", 2.5), ("tilt_front_vectored", 0)])
def test_yaw_error_filter(how, want):
    """QuadPlane tuning guide: 2.5, and off with vectored yaw."""
    assert fine({"initial_tune": True}, lift_layout="quad_x", transition=how, surfaces="standard")["Q_A_RAT_YAW_FLTE"] == want


# ---------------------------------------------------------------- yaw acceleration
@pytest.mark.parametrize("d,expected", [(1, 75), (6, 75), (8, 71.2), (10, 67.5), (15, 56.2), (20, 45), (25, 33.8), (30, 22.5), (60, 22.5)])
def test_yaw_acceleration_table(d, expected):
    assert quadplane.initial_yaw_acceleration(d) == pytest.approx(expected, abs=.06)


@given(st.floats(1, 60), st.floats(1, 60))
@settings(max_examples=80, deadline=None)
def test_yaw_acceleration_falls_with_the_diameter(a, b):
    small, big = sorted((a, b))
    assert 22.5 <= quadplane.initial_yaw_acceleration(big) <= quadplane.initial_yaw_acceleration(small) <= 75


@pytest.mark.parametrize("v,name,value", [("4.5", "Q_A_ACCEL_Y_MAX", 6750), ("4.6", "Q_A_ACCEL_Y_MAX", 6750), ("4.7", "Q_A_ACC_Y_MAX", 67.5)])
def test_yaw_acceleration_unit(v, name, value):
    assert fine(v=v)[name] == value


# ---------------------------------------------------------------- airframe
@pytest.mark.parametrize("layout,cls,typ,n", [("quad_x", 1, 1, 4), ("quad_plus", 1, 0, 4), ("hexa_x", 2, 1, 6), ("octa_x", 3, 1, 8), ("tri", 7, None, 3)])
def test_lift_layouts(layout, cls, typ, n):
    p = fine(lift_layout=layout, transition="separate", surfaces="standard")
    assert p["Q_ENABLE"] == 1 and p["Q_FRAME_CLASS"] == cls and p.get("Q_FRAME_TYPE") == typ and "FRAME_CLASS" not in p
    lift = {o: f for o, f in functions(p).items() if o >= 5}
    assert lift == ({5: 33, 6: 34, 8: 36, 11: 39} if layout == "tri" else {5 + i: 33 + i for i in range(n)})      # 39: tail servo, 33...40: Motor1...8


SURFACES = {"standard": {1: "Aileron", 2: "Elevator", 4: "Rudder"}, "aileron_elevator": {1: "Aileron", 2: "Elevator"}, "elevon": {1: "ElevonLeft", 2: "ElevonRight"},
            "vtail": {1: "Aileron", 2: "VTailLeft", 4: "VTailRight"}, "none": {}}


@pytest.mark.parametrize("surf", SURFACES)
@pytest.mark.parametrize("transition", ["separate", "none", "tailsitter"])
def test_control_surfaces(surf, transition):
    r = plane(lift_layout="quad_x", transition=transition, surfaces=surf)
    p = values(r)
    low = {o: w for o, w in named(p).items() if o <= 4}
    assert low == {**SURFACES[surf], **({3: "Throttle"} if transition == "separate" else {})}
    for o in {1, 2, 3, 4} - low.keys():
        assert p[f"SERVO{o}_FUNCTION"] == 0            # the ArduPlane default must not move an output the user thinks is free
    assert has(r["critical"], "no control surfaces") is (surf == "none" and transition != "tailsitter")


@pytest.mark.parametrize("layout,how,mask_,typ,servos", [
    ("quad_x", "tilt_front", 0b101, 0, {9: "TiltMotorsFront"}), ("tri", "tilt_front", 0b11, 0, {9: "TiltMotorsFront"}),
    ("quad_x", "tilt_front_vectored", 0b101, 2, {9: "TiltMotorFrontLeft", 10: "TiltMotorFrontRight"}),
    ("tri", "tilt_front_vectored", 0b11, 2, {9: "TiltMotorFrontLeft", 10: "TiltMotorFrontRight"}),
    ("quad_x", "tilt_all", 0b1111, 0, {9: "TiltMotorsFront", 10: "TiltMotorsRear"}), ("tri", "tilt_all", 0b1011, 0, {9: "TiltMotorsFront", 10: "TiltMotorsRear"}),
    ("quad_plus", "tilt_all", 0b1111, 0, {9: "TiltMotorsFront", 10: "TiltMotorsRear"}), ])
def test_tilt_rotors(layout, how, mask_, typ, servos):
    """A wrong bit tilts a rear motor forward in hover."""
    p = fine(lift_layout=layout, transition=how)
    assert (p["Q_TILT_ENABLE"], p["Q_TILT_MASK"], p["Q_TILT_TYPE"]) == (1, mask_, typ)
    assert {o: w for o, w in named(p).items() if "TiltMotor" in w and "Tail" not in w} == servos
    assert "Throttle" not in named(p).values()


@pytest.mark.parametrize("layout,n", [("hexa_x", 6), ("octa_x", 8)])
def test_all_motors_tilt(layout, n):
    p = fine(lift_layout=layout, transition="tilt_all", out_tilt_1=13, out_tilt_2=14)
    assert p["Q_TILT_MASK"] == 2 ** n - 1


@pytest.mark.parametrize("layout", ["quad_plus", "hexa_x", "octa_x"])
@pytest.mark.parametrize("how", ["tilt_front", "tilt_front_vectored"])
def test_front_tilt_needs_a_known_front_pair(layout, how):
    r = plane(lift_layout=layout, transition=how, out_tilt_1=13, out_tilt_2=14)
    assert has(r["errors"], "tilting front motors") and has([a["msg"] for a in r["alerts"] if a["step"] == "frame"], "tilting")


@pytest.mark.parametrize("how,tail", [("separate", True), ("none", True), ("tilt_front", True), ("tilt_all", True), ("tilt_front_vectored", False)])
def test_tricopter_tail_servo(how, tail):
    assert ("Motor7/TailTiltServo" in named(fine(lift_layout="tri", transition=how)).values()) is tail


@pytest.mark.parametrize("surfaces,enable,options", [("elevon", 1, 0), ("vtail", 1, 0), ("none", 2, 1 << 18)])
def test_tailsitter(surfaces, enable, options):
    """2 ("always") is for aircraft without control surfaces; ArduPlane then sets bit 18 of Q_OPTIONS itself (tailsitter.cpp)."""
    p = fine(lift_layout="quad_x", transition="tailsitter", surfaces=surfaces)
    assert (p["Q_TAILSIT_ENABLE"], p["Q_OPTIONS"]) == (enable, options) and not any(k.startswith("Q_TILT") for k in p)


def test_tailsitter_keeps_the_options_of_the_user():
    assert fine(lift_layout="quad_x", transition="tailsitter", surfaces="none", q_options=5)["Q_OPTIONS"] == 5 | 1 << 18


def test_tailsitter_needs_four_motors():
    assert has(plane(lift_layout="tri", transition="tailsitter")["errors"], "tricopter", "tailsitter")


@pytest.mark.parametrize("thrust,level", [(1000, "critical"), (6400, "critical"), (6600, "warnings"), (8800, "warnings"), (9100, None)])
def test_thrust_of_the_lift_motors(thrust, level):
    """20 kg on four lift motors: hovering needs 5 kg each."""
    r = plane(lift_layout="quad_x", auw_g=20000, over={"motor": {"kv": 300, "max_thrust_g": thrust}})
    for lv in ("critical", "warnings"):
        assert has(r[lv], "Motor: thrust is") is (lv == level), lv
    assert not has(plane(lift_layout="quad_x", over={"motor": {"kv": 300, "max_thrust_g": 1000}})["critical"], "thrust is")


@pytest.mark.parametrize("n,missing", [(6, "7, 8"), (8, None)])
def test_outputs_of_the_board(n, missing):
    r = plane(lift_layout="quad_x", over={"flight_controller": dict(FC, motor_outputs=n)})
    assert has(r["critical"], f"uses output {missing} ") is (missing is not None) and has(r["critical"], "uses output") is (missing is not None)


# ---------------------------------------------------------------- outputs
def test_custom_lift_outputs():
    p = fine(lift_layout="quad_x", lift_outputs="9, 10,11 12")
    assert [functions(p)[o] for o in (9, 10, 11, 12)] == [33, 34, 35, 36] and 5 not in functions(p)


@pytest.mark.parametrize("text,given", [("5,6,7", 3), ("5,6,7,8,9", 5)])
def test_number_of_lift_outputs(text, given):
    r = plane(lift_layout="quad_x", lift_outputs=text)
    assert has(r["errors"], "4 lift motor outputs are needed", f"{given} given")


def test_unreadable_lift_outputs():
    assert has(plane(lift_layout="quad_x", lift_outputs="5,6,x,8")["errors"], "QuadPlane", "'x'")


@pytest.mark.parametrize("text", ["5,6,7,17", "0,6,7,8"])
def test_output_numbers_outside_1_to_16(text):
    assert has(plane(lift_layout="quad_x", lift_outputs=text)["errors"], "not between 1 and 16")


@pytest.mark.parametrize("air", [{"lift_outputs": "1,6,7,8"}, {"lift_outputs": "5,5,7,8"}, {"out_1": 2}, {"out_3": 5}, {"out_4": 8},
                                 {"transition": "tilt_front", "out_tilt_1": 5}, {"transition": "tilt_front_vectored", "out_tilt_1": 10}])
def test_no_output_can_have_two_functions(air):
    r = plane(**{"lift_layout": "quad_x", **air})
    assert has(r["errors"], "is used by both") and any(a["blocking"] and a["step"] == "frame" for a in r["alerts"])


@pytest.mark.parametrize("field,what,air", [("out_1", "aileron", {}), ("out_2", "elevator", {}), ("out_3", "forward motor", {}), ("out_4", "rudder", {}),
                                            ("out_tilt_1", "left tilt", {"transition": "tilt_front_vectored"})])
def test_missing_output_of_the_airframe(field, what, air):
    """Called directly: the schema default fills an empty field, a template without data does not."""
    from app.rules import Builder
    b = Builder(vehicle="plane")
    vals = {"lift_layout": "quad_x", "transition": "separate", "surfaces": "standard", "out_1": 1, "out_2": 2, "out_3": 3, "out_4": 4, "out_tilt_1": 9,
            "out_tilt_2": 10, **air, field: None}
    quadplane.rule_airframe(b, vals, None)
    assert has(b.errors, "output", what, "missing")


@settings(max_examples=120, deadline=None)
@given(st.sampled_from(sorted(quadplane.LAYOUT)), st.sampled_from(["separate", "none", "tilt_all", "tilt_front", "tilt_front_vectored", "tailsitter"]),
       st.sampled_from(sorted(SURFACES)), st.lists(st.integers(1, 16), min_size=8, max_size=8), st.lists(st.integers(1, 16), min_size=7, max_size=7),
       st.sampled_from(VERSIONS))
def test_any_airframe_is_complete_or_refused(layout, how, surf, lift, outs, v):
    n = quadplane.LAYOUT[layout][2]
    air = {"lift_layout": layout, "transition": how, "surfaces": surf, "lift_outputs": ",".join(map(str, lift[:n])),
           **dict(zip(("out_1", "out_2", "out_3", "out_4", "out_tilt_1", "out_tilt_2", "out_tail"), outs))}
    r = plane(v=v, **air)
    if r["errors"]:
        assert any(a["blocking"] for a in r["alerts"])
        return
    p = values(r)
    fn = [f for f in functions(p).values() if f]
    assert len(fn) == len(set(fn))
    expected = {33, 34, 36} if layout == "tri" else {33 + i for i in range(n)}
    assert expected <= set(fn) and all(x["known"] for x in r["params"])
    assert {functions(p)[o] for o in lift[:n]} == expected
    if "Q_TILT_MASK" in p:
        assert int(p["Q_TILT_MASK"]) & ~sum(1 << (f - 33) for f in expected) == 0           # only motors that exist tilt


# ---------------------------------------------------------------- ESC on the lift outputs
def test_masks_follow_the_lift_outputs():
    esc = {"protocol": "dshot600", "firmware": "blheli32", "bidir": True, "reversed": "2"}
    p = fine(over={"esc": esc}, lift_layout="quad_x", lift_outputs="9,10,11,12")
    assert p["SERVO_BLH_BDMASK"] == mask([9, 10, 11, 12]) and p["SERVO_BLH_RVMASK"] == mask([10]) and p["Q_M_PWM_TYPE"] == 6
    p = fine(over={"esc": esc}, lift_layout="tri")
    assert p["SERVO_BLH_BDMASK"] == mask([5, 6, 8])
    p = fine(over={"esc": {"protocol": "dronecan"}}, lift_layout="tri")
    assert p["CAN_D1_UC_ESC_BM"] == mask([5, 6, 8]) and "Q_M_PWM_TYPE" not in p and "Q_M_PWM_MIN" not in p


@pytest.mark.parametrize("esc,lo,hi", [({"protocol": "pwm"}, 1000, 2000), ({"protocol": "pwm", "pwm_min": 1100, "pwm_max": 1940}, 1100, 1940),
                                       ({"protocol": "oneshot125", "pwm_max": 1900}, 1000, 1900), ({"protocol": "dshot600", "firmware": "blheli32"}, 1000, 2000)])
def test_end_points_of_the_lift_escs(esc, lo, hi):
    p = fine(over={"esc": esc})
    assert (p["Q_M_PWM_MIN"], p["Q_M_PWM_MAX"]) == (lo, hi)


def test_end_points_typed_by_the_user_stay():
    p = fine(over={"esc": {"protocol": "pwm", "_overrides": "Q_M_PWM_MIN=1200"}})
    assert (p["Q_M_PWM_MIN"], p["Q_M_PWM_MAX"]) == (1200, 2000)


# ---------------------------------------------------------------- failsafes: the numbers mean other things than in ArduCopter
def meaning(v, name, value):
    return versions.metadata(v, "plane")[name]["v"].get(str(int(value)))


@pytest.mark.parametrize("v", VERSIONS)
def test_failsafe_actions(v):
    p = fine(v=v, over={"telemetry": TEL})
    assert meaning(v, "BATT_FS_LOW_ACT", p["BATT_FS_LOW_ACT"]) == "RTL" and meaning(v, "BATT_FS_CRT_ACT", p["BATT_FS_CRT_ACT"]).upper() == "QLAND"
    assert meaning(v, "FS_GCS_ENABL", p["FS_GCS_ENABL"]) == "Heartbeat" and meaning(v, "FS_LONG_ACTN", p["FS_LONG_ACTN"]) == "ReturnToLaunch"
    assert meaning(v, "THR_FAILSAFE", p["THR_FAILSAFE"]) == "Enabled" and p["MAV_GCS_SYSID" if v == "4.7" else "SYSID_MYGCS"] == 254


def test_failsafes_off_or_without_monitor():
    over = {"telemetry": TEL, "rc_receiver": None}
    assert not {"BATT_FS_LOW_ACT", "FS_GCS_ENABL", "FS_LONG_ACTN"} & fine({"failsafes": False}, over=over).keys()
    assert "BATT_FS_LOW_ACT" not in fine(over={"power_module": [{"monitor": 0}]})
    assert "FS_GCS_ENABL" not in fine()


# What the option text says -> action of ArduPlane, and whether the user must be told that it is another one
ACTIONS = {"None": ({"None", "Warn only"}, False), "Land": ({"QLand"}, False), "RTL": ({"RTL"}, False), "SmartRTL / RTL": ({"RTL"}, True), "SmartRTL / Land": ({"RTL"}, True),
           "Terminate": ({"Terminate"}, False), "Auto DO_LAND_START / RTL": ({"Land"}, False), "Brake / Land": ({"QLand"}, True)}


@pytest.mark.parametrize("v", VERSIONS)
@pytest.mark.parametrize("n,prefix", [(0, "BATT"), (1, "BATT2")])
@pytest.mark.parametrize("field,name", [("fs_low_act", "FS_LOW_ACT"), ("fs_crt_act", "FS_CRT_ACT")])
def test_chosen_battery_action_keeps_its_meaning(v, n, prefix, field, name):
    """3 is 'SmartRTL / RTL' in ArduCopter and 'Terminate' (motors off in the air) in ArduPlane."""
    options = next(f for f in catalog.category("battery")["fields"] if f["id"] == field)["options"]
    assert {o["label"] for o in options} == set(ACTIONS)              # a new choice needs a translation
    for o in options:
        bats = [dict(BASE["battery"][0]), dict(BASE["battery"][0])]
        bats[n][field] = o["value"]
        r = plane(v=v, over={"battery": bats, "power_module": [{"monitor": 21}] * 2})
        allowed, other = ACTIONS[o["label"]]
        p = next(x for x in r["params"] if x["name"] == f"{prefix}_{name}")
        assert not r["errors"] and meaning(v, p["name"], p["value"]).upper() in {a.upper() for a in allowed} and not p["issues"], o
        assert has(r["warnings"], o["label"], "does not exist on ArduPlane") is other


def test_battery_action_typed_by_the_user_is_not_translated():
    assert fine(over={"battery": [dict(BASE["battery"][0], _overrides="BATT_FS_LOW_ACT=6")]})["BATT_FS_LOW_ACT"] == 6


@pytest.mark.parametrize("part,field,name,choices,on", [
    ("telemetry", "gcs_failsafe", "FS_GCS_ENABL", range(8), "Heartbeat"), ("rc_receiver", "fs_action", "THR_FAILSAFE", (0, 1, 3, 4, 5, 7), "Enabled")])
def test_chosen_link_loss_action(part, field, name, choices, on):
    """ArduPlane: on/off here, the action is FS_LONG_ACTN. Its default 0 would continue an AUTO flight although the text says RTL."""
    base = {"telemetry": TEL[0], "rc_receiver": BASE["rc_receiver"]}
    for c in choices:
        value = dict(base[part], **{field: c})
        over = {"telemetry": None, "rc_receiver": None, part: [value] if part == "telemetry" else value}
        r = plane({"failsafes": False}, over=over)
        p = values(r)
        assert meaning("4.7", name, p[name]) == (on if c else "Disabled")
        assert ("FS_LONG_ACTN" in p) is bool(c) and (not c or meaning("4.7", "FS_LONG_ACTN", p["FS_LONG_ACTN"]) == "ReturnToLaunch")
        assert has(r["warnings"], "does not exist on ArduPlane; RTL is used") is (c > 1)


def test_failsafe_exceptions_of_arducopter_are_not_dropped_silently():
    r = plane(over={"rc_receiver": dict(BASE["rc_receiver"], fs_options=[0])})
    assert has(r["warnings"], "Failsafe exceptions", "not applied") and "FS_OPTIONS" not in values(r)


# ---------------------------------------------------------------- fence, RTL, notes
@pytest.mark.parametrize("radius,warn", [(299, True), (300, False), (1000, False)])
def test_fence(radius, warn):
    r = plane({"fence_radius": radius, "fence_alt_max": 100})
    p = values(r)
    assert (p["FENCE_ENABLE"], p["FENCE_TYPE"], p["FENCE_ACTION"], p["FENCE_ALT_MAX"], p["FENCE_RADIUS"]) == (1, 7, 1, 100, radius)
    assert meaning("4.7", "FENCE_ACTION", 1) == "RTL" and has(r["warnings"], "needs room to turn") is warn


def test_fence_without_gps_or_switched_off():
    p = fine(over={"gps": None})
    assert p["FENCE_TYPE"] == 1 and "FENCE_RADIUS" not in p
    assert not any(k.startswith("FENCE") for k in fine({"fence": False}))


@pytest.mark.parametrize("mode,warn", [(0, True), (1, False), (3, False), (None, True)])
def test_circling_after_rtl_is_told(mode, warn):
    r = plane(lift_layout="quad_x", rtl_mode=mode)
    assert has(r["warnings"], "circles over home") is warn and values(r)["Q_RTL_MODE"] == (mode or 0)


def test_the_vtol_frame_replaces_the_copter_frame():
    both = gen(vtol_frame={"lift_layout": "quad_x"})
    assert both["vehicle"] == "plane" and both["firmware"] == "ArduPlane" and not both["errors"]
    names = values(both).keys()
    assert not any(n.startswith(("MOT_", "ATC_", "FRAME_")) for n in names)
    assert has(both["notes"], "QAUTOTUNE") and has(both["notes"], "without propellers")


# ---------------------------------------------------------------- every option exists in every firmware
@pytest.mark.parametrize("v", VERSIONS)
def test_all_airframes_use_only_arduplane_parameters(v):
    esc = {"protocol": "dshot600", "firmware": "blheli32", "bidir": True, "spool_time": .5, "safe_disarm": 1, "dshot_rate": 1}
    motor = dict(BASE["motor"], spin_arm=.1, spin_min=.15, spin_max=.95, yaw_headroom=200, bat_curr_max=100)
    for how, surf in itertools.product(["separate", "none", "tilt_all", "tilt_front", "tilt_front_vectored", "tailsitter"], SURFACES):
        r = plane(v=v, over={"esc": esc, "motor": motor, "telemetry": TEL}, lift_layout="quad_x", transition=how, surfaces=surf, cruise_speed_ms=18, assist_speed=12)
        assert not r["errors"] and [p["name"] for p in r["params"] if not p["known"]] == [], (how, surf)


@pytest.mark.parametrize("fc", [dict(FC, iomcu=True), FC])
def test_io_processor_board(fc):
    p = fine(over={"flight_controller": fc})
    assert (p.get("BRD_IO_DSHOT") == 1) is fc["iomcu"]
