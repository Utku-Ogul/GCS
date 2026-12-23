"""Safety rules for commands, parameters, takeoff, far targets, the operator's view and the operator presence."""
import math
from types import SimpleNamespace

import pytest
from pymavlink import mavutil

from app import safety, versions
from app.i18n import LANG
from app.safety import SafetyError

NAN, INF = math.nan, math.inf
MAV_CMD = {c: e.name for c, e in mavutil.mavlink.enums["MAV_CMD"].items() if "ENUM_END" not in e.name}

# Written down here on purpose: a command added to the application's allow list must be a deliberate decision in both places.
HARMLESS = {178, 179, 181, 183, 195, 197, 203, 205, 2000, 2001, 2500, 2501, 511, 512, 520}
GROUND_ONLY = {241, 246, 42424, 42425, 42426, 42429}


def refused(fn, *a, **kw) -> SafetyError:
    with pytest.raises(SafetyError) as e:
        fn(*a, **kw)
    assert str(e.value).strip()
    return e.value


def test_safety_error_defaults():
    e = SafetyError("x")
    assert (str(e), e.code, e.need_confirm) == ("x", 409, False)
    e = SafetyError("y", 422, True)
    assert (e.code, e.need_confirm) == (422, True)


# ------------------------------------------------------------------ general command endpoint
@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("cmd", sorted(MAV_CMD), ids=lambda c: MAV_CMD[c])
def test_every_mavlink_command_is_decided(cmd, armed):
    if cmd in HARMLESS or (cmd in GROUND_ONLY and not armed):
        assert safety.check_command(cmd, [0.0, 5.0 if cmd == 178 else 0.0, *[0.0] * 5], armed) is None
    else:
        e = refused(safety.check_command, cmd, [0.0] * 7, armed)
        assert e.code == (409 if cmd in GROUND_ONLY else 403)
        assert not e.need_confirm              # no confirmation may ever open this door


def test_allow_list_is_exactly_the_reviewed_one():
    assert set(safety.ALLOWED_COMMANDS) == HARMLESS | GROUND_ONLY


@pytest.mark.parametrize("cmd", [-1, 0, 65535, 65536, 31010, 246 + 65536, 10**9])
def test_unknown_command_numbers_refused(cmd):
    assert refused(safety.check_command, cmd, [], False).code == 403


@pytest.mark.parametrize("name", ["COMPONENT_ARM_DISARM", "DO_FLIGHTTERMINATION", "DO_PARACHUTE", "DO_MOTOR_TEST", "DO_REPOSITION",
                                  "PREFLIGHT_STORAGE", "DO_SET_MODE", "DO_FENCE_ENABLE", "NAV_TAKEOFF", "NAV_LAND", "DO_AUX_FUNCTION",
                                  "DO_SET_ACTUATOR", "DO_SET_PARAMETER", "DO_ENGINE_CONTROL", "DO_INVERTED_FLIGHT"])
def test_dangerous_commands_by_their_mavlink_name(name):
    cmd = getattr(mavutil.mavlink, "MAV_CMD_" + name)
    for armed in (False, True):
        assert refused(safety.check_command, cmd, [1, 1], armed).code == 403


@pytest.mark.parametrize("bad", [NAN, INF, -INF])
@pytest.mark.parametrize("pos", range(7))
def test_nonfinite_parameter_refused_in_every_position(pos, bad):
    p = [0.0] * 7
    p[pos] = bad
    for cmd in (178, 246, 241):
        assert refused(safety.check_command, cmd, p, False).code == 422


@pytest.mark.parametrize("n", range(8))
def test_missing_parameters_count_as_zero(n):
    assert safety.check_command(205, [1.0] * n, True) is None


@pytest.mark.parametrize("speed,ok", [(0.1, True), (5, True), (100, True), (-1, True), (-2, True), (0, False), (-3, False), (-0.5, False), (100.1, False), (9999, False)])
def test_speed_must_be_possible(speed, ok):
    if ok:
        assert safety.check_command(178, [1, speed, -1, 0], True) is None
    else:
        assert refused(safety.check_command, 178, [1, speed, -1, 0], True).code == 422


# ArduPilot SRV_Channel: Motor1-8 = 33-40, Motor9-12 = 82-85
MOTORS_1_12 = [*range(33, 41), *range(82, 86)]


@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("fn", MOTORS_1_12)
def test_servo_command_never_drives_a_motor(fn, armed):
    e = refused(safety.check_command, 183, [5, 1900], armed, float(fn))
    assert e.code == 403 and "SERVO5" in str(e) and str(fn) in str(e)


@pytest.mark.parametrize("fn", [None, -1.0, 0.0, 1.0, 10.0, 28.0, 29.0, 51.0, 66.0, 86.0, 88.0, 94.0, 140.0, 159.0, 180.0])
def test_servo_command_on_other_outputs_allowed(fn):
    assert safety.check_command(183, [5, 1900], True, fn) is None


def test_motor_function_only_matters_for_the_servo_command():
    assert safety.check_command(181, [0, 1], True, 33.0) is None


def documented_functions(pattern):
    meta = versions.metadata("4.7", "plane")["SERVO1_FUNCTION"]["v"]
    return sorted(int(k) for k, name in meta.items() if name.startswith(pattern))


def test_motor_numbers_agree_with_the_bundled_ardupilot_metadata():
    first = [f for f in documented_functions("Motor") if f < 160]
    assert first == MOTORS_1_12


@pytest.mark.parametrize("fn", range(160, 180))
def test_servo_command_never_drives_motor_13_to_32(fn):
    assert fn in documented_functions("Motor")
    assert refused(safety.check_command, 183, [5, 1900], True, float(fn)).code == 403


@pytest.mark.parametrize("fn", [70, 73, 74, 81])
def test_servo_command_never_drives_a_plane_motor(fn):
    assert fn in documented_functions("Throttle") + [81]           # 81: BoostThrottle, documented for helicopters
    assert refused(safety.check_command, 183, [3, 1900], True, float(fn)).code == 403


@pytest.mark.parametrize("p,ok", [([1], True), ([0], True), ([3], True), ([1.5], True), ([20190226], False), ([0, 20190226], False),
                                  ([1, 20190226.0], False), ([20190225], True), ([20190227], True)])
def test_reboot_magic_in_the_first_parameters(p, ok):
    if ok:
        assert safety.check_command(246, p, False) is None
    else:
        e = refused(safety.check_command, 246, p, False)
        assert e.code == 403 and not e.need_confirm


def test_forced_reboot_refused_where_mavlink_defines_it():
    force = mavutil.mavlink.REBOOT_SHUTDOWN_CONDITIONS_FORCE
    assert force == 20190226
    assert refused(safety.check_command, 246, [1, 0, 0, 0, 0, force], False).code == 403


@pytest.mark.parametrize("pos", range(7))
@pytest.mark.parametrize("value", [20190226, 20190225.5, 20190226.4])           # float32 on the wire makes the same number of all three
def test_force_value_refused_in_every_position(pos, value):
    p = [0.0] * 7
    p[pos] = value
    assert refused(safety.check_command, 246, p, False).code == 403


@pytest.mark.parametrize("cur", [None, (40.0, 30.0)])
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("params", [[], [0], [0, 0, 0, 0, 40.0 * 0], [0, 0, 0, 0, 0, 0, 100], [0, 0, 0, 0, 91, 30], [0.5, 0, 0, 0, 40, 30], [2, 0, 0, 0, 40, 30],
                                    [NAN], [0, 0, 0, 0, NAN, 30]])
def test_home_needs_a_position(params, cur, confirm):
    e = refused(safety.check_set_home, params, cur, confirm)
    assert e.code == 422 and not e.need_confirm


def test_home_position_near_far_and_current():
    cur = (40.0, 30.0)
    assert safety.check_set_home([1], None, False) is None
    assert safety.check_set_home([0, 0, 0, 0, 40.004, 30.0, 0], cur, False) is None          # 445 m
    assert refused(safety.check_set_home, [0, 0, 0, 0, 40.005, 30.0, 0], cur, False).need_confirm      # 556 m
    assert safety.check_set_home([0, 0, 0, 0, 40.005, 30.0, 0], cur, True) is None


def test_reboot_while_armed_refused_whatever_the_parameters():
    for p in ([], [1], [1, 0, 0, 0, 0, 20190226], [20190226]):
        e = refused(safety.check_command, 246, p, True)
        assert "ARMED" in str(e) and not e.need_confirm


# The rules behind the allow list: they must hold even if somebody adds arm / mode to the list
@pytest.fixture
def wide_list(monkeypatch):
    monkeypatch.setattr(safety, "ALLOWED_COMMANDS", {**safety.ALLOWED_COMMANDS, 400: "arm", 176: "mode", 242: "offsets", 245: "storage"})


@pytest.mark.parametrize("p,armed,code", [
    ([1], False, None), ([1], True, None), ([0], False, None), ([0], True, 409),
    ([0, 21196], True, 403), ([0, 21196], False, 403), ([1, 21196], False, 403), ([0, 21195], False, None), ([0, 21197], False, None)])
def test_second_line_for_arm_and_disarm(wide_list, p, armed, code):
    if code is None:
        assert safety.check_command(400, p, armed) is None
    else:
        assert refused(safety.check_command, 400, p, armed).code == code


@pytest.mark.parametrize("armed", [False, True])
def test_second_line_for_mode(wide_list, armed):
    assert refused(safety.check_command, 176, [1, 4], armed).code == 422


@pytest.mark.parametrize("cmd", [241, 242, 245, 42424, 42425, 42426, 42429])
def test_calibration_and_storage_only_on_the_ground(wide_list, cmd):
    assert safety.check_command(cmd, [], False) is None
    assert "DISARM" in str(refused(safety.check_command, cmd, [], True))


# ------------------------------------------------------------------ parameters
FLIGHT_CRITICAL = ["FRAME_CLASS", "FRAME_TYPE", "MOT_PWM_TYPE", "SERVO_DSHOT_RATE", "SERVO_DSHOT_ESC", "SERVO_BLH_MASK", "SERVO_BLH_AUTO",
                   "CAN_P1_DRIVER", "CAN_D1_PROTOCOL", "BRD_SAFETY_DEFLT", "BRD_IO_DSHOT", "SERIAL1_PROTOCOL", "SERIAL2_BAUD",
                   "INS_ACCOFFS_X", "INS_GYROFFS_X", "AHRS_ORIENTATION", "COMPASS_ORIENT", "COMPASS_ORIENT2", "SCR_ENABLE",
                   *(f"SERVO{n}_FUNCTION" for n in (1, 4, 8, 9, 14, 16, 32))]
TUNABLE = ["ATC_RAT_RLL_P", "WPNAV_SPEED", "RTL_ALT", "FENCE_ENABLE", "SERVO1_MIN", "MOT_SPIN_MIN", "SERVO1_REVERSED", "RC1_OPTION",
           "COMPASS_USE", "AHRS_EKF_TYPE", "BATT_FS_LOW_ACT", "XSERVO1_FUNCTION"]


@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("name", FLIGHT_CRITICAL)
def test_flight_critical_parameter_is_never_changed_armed(name, confirm):
    e = refused(safety.check_param_write, name, 1.0, True, None, confirm, True)
    assert name in str(e) and not e.need_confirm
    assert safety.check_param_write(name, 1.0, False, None, confirm, True) is None


@pytest.mark.parametrize("name", TUNABLE)
def test_other_parameters_armed_need_confirmation(name):
    e = refused(safety.check_param_write, name, 1.0, True, None, False, True)
    assert e.need_confirm and e.code == 409 and name in str(e)
    assert safety.check_param_write(name, 1.0, True, None, True, True) is None
    assert safety.check_param_write(name, 1.0, False, None, False, True) is None


@pytest.mark.parametrize("name", ["Q_FRAME_CLASS", "Q_FRAME_TYPE", "Q_M_PWM_TYPE"])
def test_quadplane_frame_is_never_changed_armed(name):
    assert name in versions.metadata("4.7", "plane")
    assert not refused(safety.check_param_write, name, 1.0, True, None, True, True).need_confirm


@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("confirm", [False, True])
def test_nothing_overrides_an_incomplete_list_or_a_bad_number(armed, confirm):
    e = refused(safety.check_param_write, "RTL_ALT", 1500.0, armed, None, confirm, False)
    assert not e.need_confirm and "complete" in str(e)
    for bad in (NAN, INF, -INF):
        for have_all in (False, True):
            assert refused(safety.check_param_write, "RTL_ALT", bad, armed, None, confirm, have_all).code == 422


RANGES = [([800, 2200], 800, 2200), ((800, 2200), 800, 2200), (["800", "2200"], 800, 2200), ("0..2", 0, 2), ("0 2", 0, 2), ("-180 180", -180, 180),
          ("-1..1", -1, 1), ("0.5..1.5", 0.5, 1.5), ([-10.5, -0.5], -10.5, -0.5), ([0, 0], 0, 0), ([1, 5, 9], 1, 5)]


@pytest.mark.parametrize("rng,lo,hi", RANGES)
def test_documented_range_limits_belong_to_the_range(rng, lo, hi):
    meta = {"r": rng}
    for v in (lo, hi, (lo + hi) / 2):
        assert safety.check_param_write("X", float(v), False, meta, False, True) is None
    for v in (math.nextafter(lo, -INF), math.nextafter(hi, INF), lo - 1000, hi + 1000):
        e = refused(safety.check_param_write, "X", v, False, meta, False, True)
        assert e.need_confirm and e.code == 409
        assert safety.check_param_write("X", v, False, meta, True, True) is None


@pytest.mark.parametrize("meta", [None, {}, {"r": None}, {"r": ""}, {"r": []}, {"r": [1]}, {"r": "abc"}, {"r": "1"}, {"r": ["a", "b"]},
                                  {"r": [None, 1]}, {"r": 5}, {"h": "no range"}])
def test_unusable_range_metadata_does_not_block_the_operator(meta):
    assert safety.check_param_write("X", 1e6, False, meta, False, True) is None
    assert refused(safety.check_param_write, "X", 1e6, True, meta, False, True).need_confirm      # the armed rule still holds


# ------------------------------------------------------------------ takeoff
@pytest.mark.parametrize("alt", [0, -1, -0.0, 0.999999, math.nextafter(1, 0), NAN, INF, -INF, -1e9])
@pytest.mark.parametrize("confirm", [False, True])
def test_impossible_takeoff_altitude_cannot_be_confirmed(alt, confirm):
    e = refused(safety.check_takeoff_alt, alt, None, confirm)
    assert e.code == 422 and not e.need_confirm


@pytest.mark.parametrize("limit,effective", [(None, 120), (0, 120), (0.0, 120), (30, 30), (100.5, 100.5), (400, 400)])
def test_takeoff_limit_is_inclusive(limit, effective):
    for ok in (1, effective / 2 + 1, effective):
        assert safety.check_takeoff_alt(ok, limit, False) is None
    above = math.nextafter(effective, INF)
    e = refused(safety.check_takeoff_alt, above, limit, False)
    assert e.need_confirm and f"{effective:g}" in str(e)
    assert safety.check_takeoff_alt(above, limit, True) is None


# ------------------------------------------------------------------ far targets
M_PER_DEG = math.pi * 6371000 / 180


@pytest.mark.parametrize("kind,limit", [("goto", 1000), ("home", 500), ("anything else", 500)])
@pytest.mark.parametrize("north,east", [(1, 0), (-1, 0), (0, 1), (0, -1)])
def test_far_limit_in_every_direction(kind, limit, north, east):
    cur = (60.0, 20.0)                        # a degree of longitude is half as long here: swapped axes would show

    def target(m):
        return cur[0] + north * m / M_PER_DEG, cur[1] + east * m / (M_PER_DEG * math.cos(math.radians(60)))
    assert safety.check_far(kind, cur, target(limit - 1), False) is None
    e = refused(safety.check_far, kind, cur, target(limit + 1), False)
    assert e.need_confirm and e.code == 409 and str(limit + 1) in str(e) and str(limit) in str(e)
    assert safety.check_far(kind, cur, target(limit + 1), True) is None


@pytest.mark.parametrize("kind,limit", [("goto", 1000.0), ("home", 500.0)])
def test_far_limit_is_inclusive(monkeypatch, kind, limit):
    monkeypatch.setattr(safety, "distance_m", lambda *a: limit)
    assert safety.check_far(kind, (1, 1), (2, 2), False) is None
    monkeypatch.setattr(safety, "distance_m", lambda *a: math.nextafter(limit, INF))
    assert refused(safety.check_far, kind, (1, 1), (2, 2), False).need_confirm


def test_target_close_by_across_the_date_line():
    assert safety.check_far("goto", (-17.0, 179.999), (-17.0, -179.999), False) is None


BAD_TARGETS = [(NAN, 30), (40, NAN), (INF, 30), (40, -INF), (90.0001, 30), (-90.0001, 30), (40, 180.0001), (40, -180.0001), (0, 0), (-0.0, 0.0),
               (9e-8, -9e-8), (400000000, 300000000)]


@pytest.mark.parametrize("target", BAD_TARGETS)
@pytest.mark.parametrize("cur", [None, (40.0, 30.0)])
@pytest.mark.parametrize("confirm", [False, True])
def test_invalid_target_cannot_be_confirmed(target, cur, confirm):
    e = refused(safety.check_far, "goto", cur, target, confirm)
    assert e.code == 422 and not e.need_confirm


@pytest.mark.parametrize("target", [(90, 180), (-90, -180), (0, 30), (40, 0), (2e-7, 0), (0, -2e-7)])
def test_extreme_but_valid_targets(target):
    assert safety.check_far("goto", target, target, False) is None


# ------------------------------------------------------------------ the operator's view
SAFE = ["RTL", "LAND", "BRAKE", "SMART_RTL", "LOITER", "ALT_HOLD", "POSHOLD", "QLAND", "QRTL", "QLOITER", "QHOVER"]


@pytest.mark.parametrize("mode", SAFE)
@pytest.mark.parametrize("seen", [(None, None), ("AUTO", None), (None, "0"), ("AUTO", "999999"), ("AUTO", "nonsense"), ("GUIDED", "0")])
def test_safe_modes_are_always_reachable(mode, seen):
    assert safety.check_view(*seen, "AUTO", mode) is None


@pytest.mark.parametrize("mode", ["AUTO", "GUIDED", "STABILIZE", "ACRO", "FLIP", "THROW", "AUTOTUNE", "MANUAL", "TRAINING", "", "rtl", " RTL", None])
def test_other_modes_need_a_current_view(mode):
    refused(safety.check_view, "LOITER", "99999", "LOITER", mode)
    refused(safety.check_view, None, None, "LOITER", mode)
    assert safety.check_view("LOITER", "100", "LOITER", mode) is None


@pytest.mark.parametrize("age,ok", [("0", True), ("2499", True), ("2500", True), ("2500.0", True), ("2500.01", False), ("2501", False), ("1e9", False),
                                    ("inf", False), ("", False), ("abc", False), ("12 ms", False), ("0x10", False)])
def test_age_of_the_view(age, ok):
    if ok:
        assert safety.check_view("AUTO", age, "AUTO") is None
    else:
        e = refused(safety.check_view, "AUTO", age, "AUTO")
        assert e.code == 409 and not e.need_confirm


@pytest.mark.parametrize("age", ["NaN", "nan", "-nan"])
def test_age_nan_is_not_a_current_view(age):
    refused(safety.check_view, "AUTO", age, "AUTO")


@pytest.mark.parametrize("seen,age", [(None, "0"), ("AUTO", None), (None, None)])
def test_missing_view_refused(seen, age):
    assert "view" in str(refused(safety.check_view, seen, age, "AUTO"))


def test_changed_mode_refused():
    e = refused(safety.check_view, "LOITER", "0", "RTL")
    assert "LOITER" in str(e) and "RTL" in str(e)
    assert safety.check_view("LOITER", "0", None) is None            # vehicle mode not known yet: nothing to compare


# ------------------------------------------------------------------ presence
@pytest.fixture
def now(monkeypatch):
    t = SimpleNamespace(v=100.0)
    monkeypatch.setattr(safety, "time", SimpleNamespace(monotonic=lambda: t.v))
    return t


def test_presence_from_first_look_to_absence(now, monkeypatch):
    monkeypatch.setattr(safety, "PRESENCE_TIMEOUT_S", 3.0)
    p = safety.Presence()
    assert p.age() is None and p.active() is False          # nobody ever looked: no heartbeat
    p.seen()
    assert p.age() == 0 and p.active() is True
    now.v = 103.0
    assert p.age() == 3.0 and p.active() is True
    now.v = math.nextafter(103.0, INF)
    assert p.active() is False
    p.seen()
    assert p.active() is True


@pytest.mark.parametrize("looks,active", [
    ([(True, True)], True), ([(False, False)], True),
    ([(False, True)], True),                                       # only the configurator was ever open: its heartbeat must not stop at arming
    ([(True, False), (False, False)], True), ([(True, False), (False, True)], False), ([(True, True), (False, True)], False),
    ([(True, True), (False, True), (True, True)], True), ([(True, True), None, (False, True)], True)])
def test_the_configurator_does_not_keep_the_heartbeat_alive_for_a_closed_flight_screen(now, looks, active):
    p = safety.Presence()
    for look in looks:
        now.v += 100
        if look:
            p.seen(flight=look[0], armed=look[1])
        else:
            p.new_vehicle()
    assert p.active() is active


def test_presence_at_clock_zero(now):
    now.v = 0.0
    p = safety.Presence()
    p.seen()
    assert p.age() == 0.0 and p.active() is True            # 0.0 is a time, not "never"


# ------------------------------------------------------------------ language
@pytest.mark.parametrize("call", [
    lambda: safety.check_command(400, [], False), lambda: safety.check_command(241, [], True), lambda: safety.check_command(183, [1], True, 33.0),
    lambda: safety.check_param_write("SERVO1_FUNCTION", 1.0, True, None, True, True),
    lambda: safety.check_param_write("X", 9.0, False, {"r": [0, 1]}, False, True), lambda: safety.check_takeoff_alt(500, None, False),
    lambda: safety.check_far("goto", (40, 30), (41, 30), False), lambda: safety.check_view("A", "9999", "A"),
    lambda: safety.check_view("LOITER", "0", "RTL")])
def test_refusals_can_be_shown_in_turkish(call):
    """A broken placeholder in a translation would turn a refusal into a server error."""
    english = str(refused(call))
    token = LANG.set("tr")
    try:
        turkish = str(refused(call))
    finally:
        LANG.reset(token)
    assert turkish != english and "{" not in turkish
