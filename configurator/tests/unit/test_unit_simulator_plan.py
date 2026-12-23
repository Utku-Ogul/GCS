"""Simulated airframe (make_plan, physics, _vtol) and the adaptation of hardware parameters (adapt)."""
import math

import pytest

from app import quadplane
from app import simulator as sim

NO_GENERATE_PARTS = {"propeller": [{"diameter_in": 10}], "battery": [{"cells": 4, "capacity_mah": 5000}], "motor": [{"max_current_a": 25}]}


def generated(monkeypatch, params=None, vehicle="copter", errors=(), files=()):
    """rules.generate replaced, so that only the translation of its result into a simulated airframe is tested."""
    calls = []

    def fake(components, options, firmware):
        calls.append((components, options, firmware))
        return {"vehicle": vehicle, "errors": list(errors), "files": list(files),
                "params": [{"name": n, "value": v} for n, v in (params or {}).items()]}
    monkeypatch.setattr(sim.rules, "generate", fake)
    return calls


def plan_of(monkeypatch, frame=None, params=None, **parts):
    generated(monkeypatch, params)
    return sim.make_plan({"frame": [frame or {"frame_class": 1, "frame_type": 1}], **parts})[0]


# ---------------------------------------------------------------- without a usable build
@pytest.mark.parametrize("components", [None, {}])
def test_no_build_is_a_standard_quad_without_generating(components, monkeypatch):
    calls = generated(monkeypatch)
    plan, result = sim.make_plan(components)
    assert result is None and calls == []
    assert (plan.vehicle, plan.model, plan.gps, plan.has_frame, plan.keep_outputs) == ("copter", "x", {3: 1}, False, False)
    assert plan.defaults == {"FRAME_CLASS": 1, "FRAME_TYPE": 1, "BATT_MONITOR": 4} and plan.physics == {} and plan.notes == []


def test_build_with_errors_is_not_used_and_says_so(monkeypatch):
    generated(monkeypatch, {"FRAME_CLASS": 2}, errors=["broken", "worse", "broken"], files=[{"name": "a.lua", "content": "x"}])
    plan, result = sim.make_plan({"frame": [{"frame_class": 2}]})
    assert result is None and plan.model == "x" and plan.defaults["FRAME_CLASS"] == 1
    assert "errors" in plan.notes[0] and plan.notes[1:] == ["broken", "worse"]


def test_options_and_firmware_reach_the_rule_engine(monkeypatch):
    calls = generated(monkeypatch)
    parts = {"frame": [{"frame_class": 1}]}
    sim.make_plan(parts, {"failsafes": True}, "4.5")
    assert calls == [(parts, {"failsafes": True}, "4.5")]


def test_plan_objects_share_no_state():
    a, b = sim.Plan(), sim.Plan()
    a.defaults["X"] = 1
    a.gps[5] = 2
    a.notes.append("n")
    a.physics["mass"] = 1
    assert (b.defaults, b.gps, b.notes, b.physics) == ({}, {3: 1}, [], {})


# ---------------------------------------------------------------- frame -> SITL model
@pytest.mark.parametrize("cls,typ,model", [
    (1, 0, "+"), (1, 1, "x"), (1, 3, "x"), (1, 12, "bfx"), (1, 18, "bfxrev"), (1, 13, "djix"), (1, 14, "cwx"), (2, 0, "hexa"), (2, 1, "hexax"),
    (2, 13, "hexa-dji"), (2, 14, "hexa-cwx"), (3, 0, "octa"), (3, 1, "octa"), (3, 13, "octa-dji"), (3, 14, "octa-cwx"), (4, 1, "octa-quad"),
    (4, 14, "octa-quad-cwx"), (12, 1, "dodeca-hexa"), (14, 14, "deca-cwx"), (14, 0, "deca")])
def test_every_known_frame_keeps_its_class_and_type(cls, typ, model, monkeypatch):
    plan = plan_of(monkeypatch, {"frame_class": cls, "frame_type": typ})
    assert plan.model == model and plan.defaults["FRAME_CLASS"] == cls and plan.defaults["FRAME_TYPE"] == typ and plan.has_frame


@pytest.mark.parametrize("cls,model", [(5, "y6"), (7, "tri")])
@pytest.mark.parametrize("typ", [0, 1, 10])
def test_y6_and_tricopter_have_one_model(cls, model, typ, monkeypatch):
    plan = plan_of(monkeypatch, {"frame_class": cls, "frame_type": typ})
    assert plan.model == model and plan.defaults["FRAME_TYPE"] == typ and plan.notes


# AP_MotorsMatrix::setup_y6_matrix and setup_octaquad_matrix: (angle, turns clockwise) of motor 1, 2, ...
@pytest.mark.parametrize("cls,typ,motors", [
    (5, 10, [(60, 1), (60, 0), (180, 1), (180, 0), (-60, 1), (-60, 0)]), (5, 11, [(180, 0), (60, 0), (-60, 0), (180, 1), (60, 1), (-60, 1)]),
    (4, 14, [(45, 0), (45, 1), (135, 1), (135, 0), (-135, 0), (-135, 1), (-45, 1), (-45, 0)])])
def test_simulated_motors_are_where_arducopter_expects_them(cls, typ, motors, monkeypatch):
    """The own models of SITL differ here: a Y6B turned over on the ground, an X8 had no yaw control."""
    ph = plan_of(monkeypatch, {"frame_class": cls, "frame_type": typ}).physics
    got = [(round(math.degrees(math.atan2(ph[f"motor{i}_position"][1], ph[f"motor{i}_position"][0]))) % 360, ph[f"motor{i}_yaw"] == sim.CW)
           for i in range(1, len(motors) + 1)]
    assert got == [(a % 360, bool(cw)) for a, cw in motors] and f"motor{len(motors) + 1}_position" not in ph


def test_default_y6_needs_no_positions(monkeypatch):
    assert "motor1_position" not in plan_of(monkeypatch, {"frame_class": 5, "frame_type": 1}).physics


@pytest.mark.parametrize("cls,typ,model,sim_type", [(1, 2, "x", 1), (2, 3, "hexax", 1), (3, 2, "octa", 1), (4, 0, "octa-quad", 1),
                                                    (12, 0, "dodeca-hexa", 1), (14, 2, "deca", 0)])
def test_layout_without_a_model_is_announced_and_the_type_matches_the_model(cls, typ, model, sim_type, monkeypatch):
    plan = plan_of(monkeypatch, {"frame_class": cls, "frame_type": typ})
    assert plan.model == model and plan.defaults["FRAME_CLASS"] == cls and plan.defaults["FRAME_TYPE"] == sim_type
    assert any("no simulator model" in n for n in plan.notes)


def test_deca_x_is_simulated_as_plus(monkeypatch):
    plan = plan_of(monkeypatch, {"frame_class": 14, "frame_type": 1})
    assert plan.model == "deca" and plan.defaults["FRAME_TYPE"] == 0 and any("plus layout" in n for n in plan.notes)


@pytest.mark.parametrize("cls", [6, 8, 9, 10, 11, 13, 16])
def test_frames_that_are_not_multicopters_of_sitl_are_refused(cls, monkeypatch):
    with pytest.raises(sim.SimError, match="no simulator model"):
        plan_of(monkeypatch, {"frame_class": cls, "frame_type": 1})


@pytest.mark.parametrize("frame,cls,typ", [({"other": 1}, 1, 1), ({"frame_class": "2", "frame_type": "0"}, 2, 0),
                                           ({"frame_class": 1.0, "frame_type": None}, 1, 1), ({"frame_class": 1, "frame_type": 0}, 1, 0)])
def test_missing_text_and_zero_values_of_the_frame(frame, cls, typ, monkeypatch):
    plan = plan_of(monkeypatch, frame)
    assert (plan.defaults["FRAME_CLASS"], plan.defaults["FRAME_TYPE"]) == (cls, typ)        # type 0 is "plus", not "missing"


def test_frame_given_as_a_dict_and_empty_instances(monkeypatch):
    generated(monkeypatch)
    assert sim.make_plan({"frame": {"frame_class": 2, "frame_type": 1}})[0].model == "hexax"
    assert sim.make_plan({"frame": [{}, {"frame_class": 3, "frame_type": 0}]})[0].model == "octa"


# ---------------------------------------------------------------- motor positions
def motor_places(plan):
    n = 1
    out = []
    while f"motor{n}_position" in plan.physics:
        out.append((plan.physics[f"motor{n}_position"], plan.physics[f"motor{n}_yaw"]))
        n += 1
    return out


def test_h_quad_motor_order_and_rotation(monkeypatch):
    """ArduPilot quad: 1 front right, 2 rear left, 3 front left, 4 rear right; H turns every motor the other way than X."""
    places = motor_places(plan_of(monkeypatch, {"frame_class": 1, "frame_type": 3}))
    assert [(p[0] > 0, p[1] > 0) for p, _y in places] == [(True, True), (False, False), (True, False), (False, True)]
    assert [y for _p, y in places] == [sim.CW, sim.CW, sim.CCW, sim.CCW]


def test_octa_x_positions(monkeypatch):
    places = motor_places(plan_of(monkeypatch, {"frame_class": 3, "frame_type": 1}))
    assert len(places) == 8 and [y for _p, y in places] == [-1, -1, 1, 1, 1, 1, -1, -1]
    angles = [math.degrees(math.atan2(p[1], p[0])) for p, _y in places]
    assert angles == pytest.approx([22.5, -157.5, 67.5, 157.5, -22.5, -112.5, -67.5, 112.5], abs=0.05)
    assert all(math.hypot(p[0], p[1]) == pytest.approx(0.35, abs=1e-3) and p[2] == 0 for p, _y in places)     # size without parts


@pytest.mark.parametrize("n,model", sorted(sim.BY_COUNT.items()))
def test_custom_frame_motor_count_picks_the_model_and_enables_scripting(n, model, monkeypatch):
    motors = [{"angle": str(i * 360 / n), "dir": "cw" if i % 2 else "ccw"} for i in range(n)]
    plan = plan_of(monkeypatch, {"frame_class": 15, "motors": motors})
    assert plan.model == model and plan.defaults["SCR_ENABLE"] == 1 and plan.defaults["FRAME_CLASS"] == 15
    places = motor_places(plan)
    assert len(places) == n and [y for _p, y in places] == [sim.CW if i % 2 else sim.CCW for i in range(n)]


@pytest.mark.parametrize("n", [0, 1, 3, 5, 7, 9, 11, 13])
def test_custom_frame_with_an_unsupported_motor_count(n, monkeypatch):
    with pytest.raises(sim.SimError, match=f"with {n} motors"):
        plan_of(monkeypatch, {"frame_class": 15, "motors": [{"angle": 0, "dir": "cw"}] * n})


def test_custom_frame_distances_are_relative_to_the_farthest_motor(monkeypatch):
    motors = [{"angle": 0, "dist": 2, "dir": "ccw"}, {"angle": 90, "dist": 4, "dir": "cw"}, {"angle": 180, "dir": "ccw"},
              {"angle": 270, "dist": 0, "dir": "anything"}]
    places = motor_places(plan_of(monkeypatch, {"frame_class": 15, "motors": motors}))
    assert [math.hypot(*p[:2]) for p, _y in places] == pytest.approx([0.175, 0.35, 0.0875, 0.0875])   # no distance: 1
    assert places[1][0][1] > 0 and places[2][0][0] < 0 and places[3][0][1] < 0 and places[3][1] == sim.CCW


def test_positions_contain_no_negative_zero():
    plan = sim.Plan()
    sim._positions(plan, [(90, 1), (180, -1), (270, 1), (0, -1)])
    for i in range(1, 5):
        assert all(math.copysign(1, v) == 1 for v in plan.physics[f"motor{i}_position"] if v == 0)


# ---------------------------------------------------------------- outputs, battery, GPS, flow
@pytest.mark.parametrize("start,keep", [(1, False), ("1", False), (None, False), (2, True), (9, True)])
def test_motor_outputs_other_than_the_first_are_not_written(start, keep, monkeypatch):
    plan = plan_of(monkeypatch, {"frame_class": 2, "frame_type": 1, "motor_output_start": start})
    assert plan.keep_outputs is keep and any("outputs 1 to 6" in n for n in plan.notes) is keep


@pytest.mark.parametrize("value,expected", [(4, 4), (3, 4), (8, 4), (9, 4), (0, None), (None, None)])
def test_battery_monitor_of_the_simulator(value, expected, monkeypatch):
    plan = plan_of(monkeypatch, params={} if value is None else {"BATT_MONITOR": value})
    assert plan.defaults.get("BATT_MONITOR") == expected


@pytest.mark.parametrize("params,gps", [
    ({"SERIAL3_PROTOCOL": 5}, {3: 1}), ({"SERIAL4_PROTOCOL": 5, "SERIAL1_PROTOCOL": 2}, {4: 1}), ({"SERIAL6_PROTOCOL": 5, "SERIAL2_PROTOCOL": 5}, {2: 1, 6: 2}),
    ({"SERIAL1_PROTOCOL": 5, "SERIAL2_PROTOCOL": 5, "SERIAL3_PROTOCOL": 5}, {1: 1, 2: 2}), ({"SERIAL9_PROTOCOL": 5}, {}), ({"SERIAL0_PROTOCOL": 5}, {})])
def test_gps_ports_follow_the_build(params, gps, monkeypatch):
    plan = plan_of(monkeypatch, params=params, gps=[{"interface": "uart"}])
    assert plan.gps == gps
    assert {n: plan.defaults.get(f"SERIAL{n}_PROTOCOL") for n in gps} == dict.fromkeys(gps, 5)


def test_gps_without_a_serial_port_stays_on_the_usual_port(monkeypatch):
    assert plan_of(monkeypatch, gps=[{"interface": "can"}]).gps == {3: 1}
    assert plan_of(monkeypatch).gps == {} and plan_of(monkeypatch, gps=[]).gps == {}


@pytest.mark.parametrize("flow,enabled", [([{"type": 5}], True), ([], False), ([{}], False)])
def test_optical_flow_is_simulated_only_when_built_in(flow, enabled, monkeypatch):
    assert (plan_of(monkeypatch, optical_flow=flow).defaults.get("SIM_FLOW_ENABLE") == 1) is enabled


# ---------------------------------------------------------------- physics from the parts
def full(monkeypatch, frame=None, params=None, motor=None, **parts):
    return plan_of(monkeypatch, {"frame_class": 1, "frame_type": 1, "auw_g": 1800, "wheelbase_mm": 450, **(frame or {})}, params,
                   **{**NO_GENERATE_PARTS, **({"motor": [motor]} if motor is not None else {}), **parts})


@pytest.mark.parametrize("missing", ["auw", "cells", "capacity_mah", "diameter_in"])
def test_missing_weight_battery_or_propeller_uses_the_standard_airframe(missing, monkeypatch):
    bat = {k: v for k, v in {"cells": 4, "capacity_mah": 5000}.items() if k != missing}
    plan = full(monkeypatch, {"auw_g": None} if missing == "auw" else None, params={"MOT_BAT_VOLT_MAX": 16.8},
                battery=[bat], propeller=[{} if missing == "diameter_in" else {"diameter_in": 10}])
    assert plan.physics["maxVoltage"] == 16.8 and "mass" not in plan.physics and any("standard 3 kg" in n for n in plan.notes)


def test_standard_airframe_without_a_voltage(monkeypatch):
    assert plan_of(monkeypatch).physics == {}


def test_thrust_curve_and_pwm_range_of_the_build_are_used(monkeypatch):
    p = full(monkeypatch, params={"MOT_THST_EXPO": 0.2, "MOT_PWM_MIN": 1100, "MOT_PWM_MAX": 1900}).physics
    assert (p["propExpo"], p["pwmMin"], p["pwmMax"]) == (0.2, 1100, 1900)
    p = full(monkeypatch).physics
    assert (p["propExpo"], p["pwmMin"], p["pwmMax"]) == (0.65, 1000, 2000)


@pytest.mark.parametrize("amps,phrase", [(None, "not entered: hover throttle is assumed to be 35 %"), (0.5, "hardly lift")])
def test_warning_about_hover_throttle(amps, phrase, monkeypatch):
    plan = full(monkeypatch, motor={"max_current_a": amps})
    assert any(phrase in n for n in plan.notes)
    assert plan.physics["hoverThrOut"] == (0.35 if amps is None else 0.8)


def test_strong_motors_give_no_hover_warning(monkeypatch):
    assert full(monkeypatch).notes == []


BASE = {"auw_g": 2000, "prop_in": 10, "motors": 4, "cells": 4, "capacity_mah": 5000, "chemistry": "lipo", "expo": 0.65, "motor_max_a": 25}


def phys(**over):
    return sim.physics(**{**BASE, **over})


def test_units_of_the_airframe_file():
    p = phys()
    assert p["mass"] == 2.0 and p["battCapacityAh"] == 5.0 and p["num_motors"] == 4 and p["refAlt"] == 0
    assert p["disc_area"] == pytest.approx(4 * math.pi * 0.127 ** 2, abs=1e-4)
    assert p["diagonal_size"] == pytest.approx(0.508) and phys(size_mm=650)["diagonal_size"] == 0.65


@pytest.mark.parametrize("chemistry,vmax,vmin", [("lipo", 4.2, 3.3), ("lipohv", 4.35, 3.3), ("liion", 4.1, 2.8)])
@pytest.mark.parametrize("cells", [3, 6, 12])
def test_voltages_per_chemistry(chemistry, vmax, vmin, cells):
    p = phys(chemistry=chemistry, cells=cells)
    assert p["maxVoltage"] == pytest.approx(vmax * cells, abs=0.006) and p["refVoltage"] == pytest.approx((vmax + vmin) / 2 * cells, abs=0.006)


def test_unknown_battery_chemistry_is_not_guessed():
    with pytest.raises(KeyError):
        phys(chemistry="nimh")


def test_hover_current_is_the_momentum_theory_power():
    p = phys()
    watts = (2 * 9.81) ** 1.5 / math.sqrt(2 * 1.225 * 4 * math.pi * 0.127 ** 2) / 0.6
    assert p["refCurrent"] * p["refVoltage"] == pytest.approx(watts, rel=0.001)


@pytest.mark.parametrize("expo", [-0.5, 0, 0.3, 0.65, 0.99, 1.0])
def test_hover_throttle_solves_the_thrust_curve(expo):
    """(1-e)*x + e*x^2 must give the share of the full thrust that the weight needs."""
    area = 4 * math.pi * 0.127 ** 2
    share = 2 * 9.81 / (4 * 25 * 15.0 * 0.6 * math.sqrt(2 * 1.225 * area)) ** (2 / 3)
    x = phys(expo=expo)["hoverThrOut"]
    e = max(expo, 0)
    assert (1 - e) * x + e * x * x == pytest.approx(share, abs=0.002)


@pytest.mark.parametrize("weight,expected", [(1, 0.1), (10_000_000, 0.8)])
def test_hover_throttle_is_limited(weight, expected):
    assert phys(auw_g=weight)["hoverThrOut"] == expected


def test_more_weight_cells_capacity_and_propeller():
    assert phys(auw_g=3000)["hoverThrOut"] > phys()["hoverThrOut"]
    assert phys(cells=6)["hoverThrOut"] < phys()["hoverThrOut"]
    assert phys(prop_in=15)["refCurrent"] < phys()["refCurrent"]
    assert phys(capacity_mah=10000)["refBatRes"] == pytest.approx(phys()["refBatRes"] / 2, abs=1e-4)


# ---------------------------------------------------------------- VTOL airframes
def vtol(raw, outputs=None):
    plan = sim.Plan()
    plan.vehicle = "plane"
    got = {f"SERVO{n}_FUNCTION": v for n, v in (outputs or {}).items()}
    layout, motors, air = sim._vtol(plan, raw, got)
    funcs = {int(k[5:-9]): v for k, v in plan.defaults.items() if k.startswith("SERVO") and k.endswith("_FUNCTION")}
    return plan, layout, motors, funcs


@pytest.mark.parametrize("lay,model,motors", [("quad_x", "quadplane", 4), ("quad_plus", "quadplane-plus", 4), ("hexa_x", "quadplane-hexax", 6),
                                              ("octa_x", "quadplane-octa", 8), ("tri", "quadplane-tri", 3)])
def test_lift_layouts(lay, model, motors):
    plan, layout, n, funcs = vtol({"lift_layout": lay})
    assert plan.model == model and n == motors and (layout is sim.OCTA_X) == (lay == "octa_x")
    assert funcs[1] == 4 and funcs[2] == 19 and funcs[3] == 70 and funcs[4] == 21
    lift = [33, 34, 36] if lay == "tri" else quadplane.MOTOR_FUNC[:motors]
    assert {f - 28: f for f in lift}.items() <= funcs.items()          # motor1 (function 33) is on output 5
    assert funcs.get(11) == (39 if lay in ("tri", "octa_x") else None)      # tail tilt servo, or motor 7 of the octa


@pytest.mark.parametrize("lay,how,model", [("tri", "tilt_front", "quadplane-tilttri"), ("tri", "tilt_front_vectored", "quadplane-tilttrivec"),
                                           ("quad_x", "tilt_front", "quadplane-tilt"), ("hexa_x", "tilt_front_vectored", "quadplane-tilt")])
def test_tilt_rotors(lay, how, model):
    plan, _l, _n, funcs = vtol({"lift_layout": lay, "transition": how})
    assert plan.model == model and funcs[3] == 0
    if how == "tilt_front_vectored":
        assert (funcs[12], funcs[13]) == (76, 75) and funcs.get(11) is None
    else:
        assert funcs[12] == 41 and funcs.get(13) == (None if lay == "tri" else 41)
    assert all(plan.defaults[f"SERVO{n}_MIN"] == 1000 and plan.defaults[f"SERVO{n}_MAX"] == 2000 for n in (12, 13))


def test_all_tilting_motors_are_refused():
    with pytest.raises(sim.SimError, match="all motors tilt"):
        vtol({"transition": "tilt_all"})


@pytest.mark.parametrize("lay,positions", [("quad_x", sim.X4), ("quad_plus", None)])
def test_tailsitter(lay, positions):
    plan, layout, _n, funcs = vtol({"lift_layout": lay, "transition": "tailsitter"})
    assert plan.model == "quadplane-copter_tailsitter" and layout == positions and funcs[3] == 0


@pytest.mark.parametrize("lay", ["tri", "hexa_x", "octa_x"])
def test_tailsitter_needs_four_motors(lay):
    with pytest.raises(sim.SimError, match="four motors"):
        vtol({"lift_layout": lay, "transition": "tailsitter"})


def test_no_forward_motor_has_no_throttle_output():
    plan, _l, _n, funcs = vtol({"transition": "none"})
    assert funcs[3] == 0 and plan.model == "quadplane"


@pytest.mark.parametrize("surfaces,suffix,expected", [("elevon", "-elevon", {1: 77, 2: 78, 4: 0}), ("vtail", "-vtail", {2: 79, 4: 80}),
                                                      ("aileron_elevator", "", {1: 4, 2: 19, 4: 0}), ("none", "", {1: 4, 2: 19, 4: 21})])
def test_control_surfaces(surfaces, suffix, expected):
    plan, _l, _n, funcs = vtol({"surfaces": surfaces})
    assert plan.model == "quadplane" + suffix and expected.items() <= funcs.items()


def test_tailsitter_without_surfaces_has_none():
    _p, _l, _n, funcs = vtol({"transition": "tailsitter", "surfaces": "none"})
    assert (funcs[1], funcs[2], funcs[4]) == (0, 0, 0)


STANDARD = {1: 4, 2: 19, 3: 70, 4: 21, 5: 33, 6: 34, 7: 35, 8: 36}


@pytest.mark.parametrize("outputs,keep", [(STANDARD, False), ({**STANDARD, 9: 0}, False), ({**STANDARD, 9: 33}, True), ({1: 4}, True),
                                          ({**STANDARD, 5: 34, 6: 33}, True), ({}, True)])
def test_other_output_assignment_of_the_build_is_kept_out(outputs, keep):
    plan, _l, _n, funcs = vtol({}, outputs)
    assert plan.keep_outputs is keep and bool(plan.notes) is keep and funcs == STANDARD


@pytest.mark.parametrize("auw,mass", [(4500, 3.0), ("6000", 4.0)])
def test_quadplane_weight_without_the_part_sitl_adds_for_the_wing(auw, mass, monkeypatch):
    generated(monkeypatch, {"Q_ENABLE": 1, "Q_FRAME_CLASS": 1, "Q_M_THST_EXPO": 0.4}, vehicle="plane")
    plan, _r = sim.make_plan({"vtol_frame": [{"auw_g": auw, "frame_class": 1}], **NO_GENERATE_PARTS})
    assert plan.vehicle == "plane" and plan.physics["mass"] == mass and plan.physics["propExpo"] == 0.4
    assert plan.defaults["Q_ENABLE"] == 1 and plan.defaults["Q_FRAME_CLASS"] == 1 and "Q_FRAME_TYPE" not in plan.defaults
    assert "FRAME_CLASS" not in plan.defaults


def test_quadplane_without_parts_uses_its_own_voltage_parameter(monkeypatch):
    generated(monkeypatch, {"Q_M_BAT_VOLT_MAX": 25.2, "MOT_BAT_VOLT_MAX": 1.0}, vehicle="plane")
    assert sim.make_plan({"vtol_frame": [{}]})[0].physics == {"maxVoltage": 25.2}


# ---------------------------------------------------------------- adapt()
KEPT = ["SERIAL0_PROTOCOL", "SERIAL0_BAUD", "BATT_VOLT_PIN", "BATT_CURR_PIN", "BATT_VOLT_MULT", "BATT_AMP_PERVLT", "BATT_AMP_OFFSET",
        "BATT2_VOLT_PIN", "BATT2_AMP_OFFSET", "BATT2_MONITOR", "BATT3_CAPACITY", "BATT9_MONITOR", "BATTA_MONITOR", "BATTG_CAPACITY",
        "AHRS_ORIENTATION", "CAN_P1_DRIVER", "CAN_D1_PROTOCOL", "BRD_SAFETY_DEFLT", "BRD_IO_DSHOT", "BRD_HEAT_TARG", "BRD_SER1_RTSCTS",
        "RNGFND1_PIN", "RNGFND2_SCALING", "RNGFND3_OFFSET", "RNGFND4_FUNCTION", "RNGFND5_ADDR"]


@pytest.mark.parametrize("name", KEPT)
@pytest.mark.parametrize("keep_outputs", [False, True])
def test_kept_parameters_are_never_written_and_say_why(name, keep_outputs):
    value, why = sim.adapt(name, 3.0, keep_outputs)
    assert value is None and why


NORMAL = ["SERIAL1_BAUD", "SERIAL10_PROTOCOL", "BATT_CAPACITY", "BATT_LOW_VOLT", "BATT_FS_LOW_ACT", "AHRS_EKF_TYPE", "BRD_SAFETY_MASK", "RNGFND1_MAX",
          "RNGFND1_ORIENT", "FENCE_ENABLE", "RTL_ALT_M", "FS_THR_ENABLE", "ARMING_CHECK", "XCAN_P1", "MOT_SPIN_ARM", "BATT_VOLT_PINX"]


@pytest.mark.parametrize("name", NORMAL)
@pytest.mark.parametrize("value", [0, 1, 7.5])
def test_safety_and_tuning_parameters_reach_the_simulator_unchanged(name, value):
    assert sim.adapt(name, value) == (value, None)


@pytest.mark.parametrize("name", ["SERVO1_FUNCTION", "SERVO16_FUNCTION", "SERVO3_REVERSED"])
def test_output_parameters_only_kept_for_other_airframes(name):
    assert sim.adapt(name, 1, keep_outputs=True)[0] is None
    assert sim.adapt(name, 1, keep_outputs=False) == (1, None)


@pytest.mark.parametrize("name", ["SERVO1_MIN", "SERVO1_MAX", "SERVO1_TRIM", "SERVO_BLH_MASK"])
def test_other_servo_parameters_are_written_even_with_fixed_outputs(name):
    assert sim.adapt(name, 1500, keep_outputs=True) == (1500, None)


@pytest.mark.parametrize("name,real,replaced", [("BATT_MONITOR", (0, 3, 4), 4.0), ("GPS_TYPE", (0, 1, 2), 1.0), ("GPS1_TYPE", (0, 1, 2), 1.0),
                                                ("GPS2_TYPE", (0, 1, 2), 1.0), ("GPS_TYPE2", (0, 1, 2), 1.0)])
@pytest.mark.parametrize("value", [0, 1, 2, 3, 4, 5, 6, 8, 9, 14, 17, 21, 25])
def test_hardware_types(name, real, replaced, value):
    got, why = sim.adapt(name, float(value))
    if value in real:
        assert (got, why) == (float(value), None)
    else:
        assert got == replaced and why


@pytest.mark.parametrize("name,replaced", [("RNGFND1_TYPE", 100.0), ("RNGFND9_TYPE", 100.0), ("FLOW_TYPE", 10.0)])
def test_sensor_types_are_simulated_only_when_enabled(name, replaced):
    for off in (0, 0.0):
        assert sim.adapt(name, off) == (off, None)
    for on in (1, 7, 27):
        got, why = sim.adapt(name, on)
        assert got == replaced and why


def test_old_name_of_the_second_gps_type_is_replaced_too():
    assert sim.adapt("GPS_TYPE2", 9)[0] == 1.0


def test_reasons_are_translated():
    from app.i18n import LANG
    token = LANG.set("tr")
    try:
        turkish = sim.adapt("CAN_P1_DRIVER", 1)[1]
    finally:
        LANG.reset(token)
    assert turkish != sim.adapt("CAN_P1_DRIVER", 1)[1]


def test_calibration_of_the_simulated_vehicle():
    c = sim.CALIBRATION
    assert c["RC3_TRIM"] == 1000 and all(c[f"RC{n}_TRIM"] == 1500 for n in (1, 2, 4, 5, 6, 7, 8))          # throttle rests at the bottom
    assert all(c[f"RC{n}_MIN"] == 1000 and c[f"RC{n}_MAX"] == 2000 for n in range(1, 9))
    assert all(c[f"INS_ACCOFFS_{a}"] != 0 for a in "XYZ") and c["COMPASS_OFS_X"] == 5 and c["COMPASS_OFS3_Z"] == -18
