"""Flight endpoints: what reaches the aircraft, bit for bit, and what must never be sent."""
import math

import pytest

from test_unit_api_support import (H, HOME, M, MODES, PARAMS, VEHICLE, args, browser, clean, client, clock, connect, need_confirm,  # noqa: F401
                                   post, refusal, seen)

from app import main
from app.flight import FLIGHT
from app.observers import DOOR
from app.settings import SETTINGS

F = "/api/flight/"
LOADING = "Loading parameters"
M_LAT = 1 / 111_194.93          # degrees of latitude per metre on the sphere the server uses (r = 6371 km)
RESULTS = {1: "TEMPORARILY_REJECTED", 2: "DENIED", 3: "UNSUPPORTED", 4: "FAILED"}


def raw(c, path, text, headers=None):
    return c.post(path, content=text, headers={**(headers or seen()), "Content-Type": "application/json"})


# ------------------------------------------------------------------ general commands: allow list
ALLOWED = [(178, [1, 12, -1]), (181, [0, 1]), (183, [9, 1500]), (195, [0, 0, 0, 0, 40.5, 30.25, 10]), (197, []), (203, [0, 0, 0, 0, 1]),
           (205, [-45, 0, 90, 0, 0, 0, 2]), (2000, [0, 0, 1]), (2001, []), (2500, [0, 1]), (2501, []), (241, [1]), (42424, [0, 1, 1]),
           (42426, []), (42429, [3]), (246, [1]), (511, [30, 100000]), (512, [148]), (520, [1])]


@pytest.mark.parametrize("cmd,params", ALLOWED)
def test_allowed_command_is_sent_unchanged(client, connect, cmd, params):
    v = connect()
    r = post(client, F + "command", {"command": cmd, "params": params})
    assert r.status_code == 200 and r.json() == {"ok": True, "result": "ok"}
    assert len(v.sent) == 1
    m = v.sent[0]
    assert (m.get_type(), m.target_system, m.target_component, m.command, m.confirmation) == ("COMMAND_LONG", 1, 1, cmd, 0)
    assert args(m) == params + [0] * (7 - len(params))


FORBIDDEN = {0: "nothing", 16: "waypoint", 20: "RTL", 21: "land", 22: "takeoff", 84: "vtol takeoff", 85: "vtol land", 176: "mode",
             182: "repeat relay", 184: "repeat servo", 185: "flight termination", 192: "reposition", 193: "pause", 207: "fence off", 208: "parachute",
             209: "motor test", 210: "inverted flight", 211: "gripper", 212: "autotune", 223: "engine", 242: "sensor offsets", 243: "uavcan",
             245: "parameter reset", 252: "override goto", 300: "mission start", 310: "arm (old)", 400: "arm", 3000: "vtol transition",
             42427: "?", 42650: "?", -1: "?", 65535: "?", 2 ** 40: "?"}


@pytest.mark.parametrize("cmd", FORBIDDEN, ids=lambda c: f"{c} {FORBIDDEN[c]}")
def test_command_outside_the_allow_list(client, connect, cmd):
    v = connect()
    for confirm in (False, True):
        assert refusal(post(client, F + "command", {"command": cmd, "params": [1, 0], "confirm": confirm}), 403)
    assert v.sent == []


@pytest.mark.parametrize("body", [{}, {"command": "241"}, {"command": 241.5}, {"command": None}, {"command": True}, {"command": 241, "params": "1"},
                                  {"command": 241, "params": ["1"]}, {"command": 241, "params": [None]}, {"command": 241, "params": [True]},
                                  {"command": 241, "confirm": 1}, {"command": 241, "confirm": "true"}])
def test_command_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, F + "command", body).status_code == 422 and v.sent == []


@pytest.mark.parametrize("cmd", [178, 183, 241, 246, 179])
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_command_with_nan(client, connect, cmd, value):
    v = connect()
    for position in range(7):
        params = ["0"] * 7
        params[position] = value
        r = raw(client, F + "command", f'{{"command": {cmd}, "params": [{",".join(params)}], "confirm": true}}')
        assert refusal(r, 422) and v.sent == [], position


def test_command_ignores_parameters_after_the_seventh(client, connect):
    v = connect()
    assert post(client, F + "command", {"command": 178, "params": [1, 2, 3, 4, 5, 6, 7, 8, 9]}).status_code == 200
    assert args(v.sent[0]) == [1, 2, 3, 4, 5, 6, 7]


@pytest.mark.parametrize("path,body", [("command", {"command": 178, "params": [1, 1e39]}), ("goto", {"lat": 40.001, "lon": 30, "alt": 1e39, "confirm": True}),
                                       ("takeoff", {"alt": 1e39, "confirm": True}), ("mission/current", {"seq": 70000})])
def test_numbers_that_do_not_fit_into_the_message(client, connect, path, body):
    connect(mode="GUIDED", armed=True)
    assert post(client, F + path, body).status_code in (409, 422)


@pytest.mark.parametrize("path,body", [("command", {"command": 178, "params": [1, 1e39]}), ("goto", {"lat": 40.001, "lon": 30, "alt": 1e39, "confirm": True}),
                                       ("takeoff", {"alt": 1e39, "confirm": True}), ("mission/current", {"seq": 70000})])
def test_numbers_that_do_not_fit_are_not_sent(client, connect, path, body):
    v = connect(mode="GUIDED", armed=True)
    assert post(client, F + path, body).status_code >= 400 and v.sent == []


# ---- answers of the vehicle
@pytest.mark.parametrize("result,name", RESULTS.items())
def test_command_refused_by_the_vehicle(client, connect, result, name):
    v = connect()
    v.results[178] = result
    r = post(client, F + "command", {"command": 178, "params": [1, 5]})
    assert r.status_code == 409 and name in r.json()["detail"] and len(v.sent) == 1


def test_refusal_carries_the_reason_the_vehicle_gave(client, connect):
    v = connect()
    v.reply("statustext", 6, b"an old text")
    v.clock.now += 4; v.beat()
    v.results[400] = 4
    v.on_message = lambda m: v.reply("statustext", 2, b"PreArm: GPS not healthy")
    detail = post(client, F + "arm", {"arm": True}).json()["detail"]
    assert "FAILED" in detail and "PreArm: GPS not healthy" in detail and "old text" not in detail


def test_command_without_an_answer(client, connect):
    v = connect()
    v.results[178] = None
    before = v.clock.now
    r = post(client, F + "command", {"command": 178, "params": [1, 5]})
    assert r.status_code == 409 and "no answer" in r.json()["detail"]
    assert {m.command for m in v.sent} == {178} and 1 <= v.clock.now - before <= 10


def test_old_answer_does_not_confirm_a_new_command(client, connect):
    v = connect()
    assert post(client, F + "command", {"command": 178, "params": [1, 5]}).status_code == 200
    v.clock.now += 0.1
    v.results[178] = None
    assert post(client, F + "command", {"command": 178, "params": [1, 9]}).status_code == 409


def test_answer_to_another_command_does_not_count(client, connect):
    v = connect()
    v.results[178] = None
    v.on_message = lambda m: v.reply("command_ack", 181, 0)
    assert post(client, F + "command", {"command": 178, "params": [1, 5]}).status_code == 409


def test_in_progress_is_not_reported_as_done(client, connect):
    v = connect()
    v.results[42424] = M.MAV_RESULT_IN_PROGRESS
    assert post(client, F + "command", {"command": 42424, "params": [0, 1]}).json()["result"] == "in_progress"


def test_accepting_a_compass_calibration_needs_one(client, connect):
    v = connect()
    r = post(client, F + "command", {"command": 42425, "params": []})
    assert r.status_code == 409 and "no compass was calibrated" in r.json()["detail"] and v.commands(42425) == []


# ---- maintenance commands
@pytest.mark.parametrize("cmd,params", [(241, [1]), (241, [0, 0, 1]), (241, [0, 0, 0, 0, 1]), (241, [0, 0, 0, 0, 2]), (42424, [0, 1, 1]),
                                        (42426, []), (42429, [1]), (246, [1])])
class TestMaintenance:
    @pytest.mark.parametrize("confirm", [False, True])
    def test_never_while_armed(self, client, connect, cmd, params, confirm):
        v = connect(armed=True)
        assert refusal(post(client, F + "command", {"command": cmd, "params": params, "confirm": confirm}), 409) and v.sent == []

    def test_needs_no_fresh_view(self, client, connect, cmd, params):
        v = connect()
        assert post(client, F + "command", {"command": cmd, "params": params}, H).status_code == 200 and len(v.sent) == 1

    def test_not_while_parameters_load(self, client, connect, cmd, params):
        v = connect()
        VEHICLE.params_loading = True
        r = post(client, F + "command", {"command": cmd, "params": params})
        assert refusal(r, 409) and LOADING in r.text and v.sent == []


@pytest.mark.parametrize("params", [[20190226], [1, 20190226], [20190226, 20190226]])
def test_forced_reboot_refused(client, connect, params):
    v = connect()
    assert refusal(post(client, F + "command", {"command": 246, "params": params, "confirm": True}), 403) and v.sent == []


# ---- servo outputs
@pytest.mark.parametrize("function", [*range(33, 41), *range(82, 86)])
@pytest.mark.parametrize("servo", [1, 9])
def test_motor_output_is_not_a_servo(client, connect, function, servo):
    v = connect(params={**PARAMS, "SERVO1_FUNCTION": 0.0, f"SERVO{servo}_FUNCTION": float(function)})
    r = post(client, F + "command", {"command": 183, "params": [servo, 1900], "confirm": True})
    assert refusal(r, 403) and f"SERVO{servo}" in r.text and v.sent == []


@pytest.mark.parametrize("function", [0, 1, 6, 7, 10, 27, 28, 32, 41, 80, 86])
def test_other_outputs_can_be_moved_also_in_flight(client, connect, function):
    v = connect(armed=True, params={**PARAMS, "SERVO9_FUNCTION": float(function)})
    assert post(client, F + "command", {"command": 183, "params": [9, 1100]}).status_code == 200
    assert args(v.sent[0])[:2] == [9, 1100]


@pytest.mark.parametrize("first,code", [("NaN", 422), ("Infinity", 422)])
def test_servo_number_not_finite(client, connect, first, code):
    v = connect()
    assert raw(client, F + "command", f'{{"command": 183, "params": [{first}, 1500]}}').status_code == code and v.sent == []


# ---- home position
def home_cmd(lat, lon, p1=0, **kw):
    return {"command": 179, "params": [p1, 0, 0, 0, lat, lon, 938], **kw}


@pytest.mark.parametrize("metres,ask", [(0, False), (499, False), (501, True), (50_000, True)])
def test_home_far_from_the_vehicle(client, connect, metres, ask):
    v = connect()
    lat = 40 + metres * M_LAT
    r = post(client, F + "command", home_cmd(lat, 30.0))
    assert need_confirm(r) is ask if ask else r.status_code == 200
    assert len(v.sent) == (0 if ask else 1)
    if ask:
        assert post(client, F + "command", home_cmd(lat, 30.0, confirm=True)).status_code == 200
    m = v.sent[0]
    assert (m.get_type(), m.command, m.param1, m.x, m.y, m.z, m.frame) == ("COMMAND_INT", 179, 0, round(lat * 1e7), 300000000, 938, 0)     # exact, above sea


@pytest.mark.parametrize("lat,lon", [(91, 30), (-91, 30), (40, 181), (40, -181), (0, 0)])
def test_home_at_an_impossible_place(client, connect, lat, lon):
    v = connect()
    assert refusal(post(client, F + "command", home_cmd(lat, lon, confirm=True)), 422) and v.sent == []


def test_home_here(client, connect):
    v = connect()
    assert post(client, F + "command", {"command": 179, "params": [1]}).status_code == 200 and args(v.sent[0]) == [1, 0, 0, 0, 0, 0, 0]


@pytest.mark.parametrize("params", [[0, 0, 0, 0, 41.0], [0, 0, 0, 0, 40.0001]])
def test_home_without_longitude(client, connect, params):
    v = connect()
    assert post(client, F + "command", {"command": 179, "params": params}).status_code in (409, 422) and v.sent == []


# ------------------------------------------------------------------ the operator must act on a fresh view
GUARDED = [("command", {"command": 178, "params": [1, 5]}), ("arm", {"arm": True}), ("takeoff", {"alt": 10}), ("goto", {"lat": 40.001, "lon": 30, "alt": 20}),
           ("mission/start", {}), ("mission/current", {"seq": 1}), ("mode", {"mode": "GUIDED"}), ("mode", {"mode": "AUTO"}), ("mode", {"mode": "STABILIZE"}),
           ("mode", {"mode": "ACRO"})]
STALE = {"no headers": H, "no age": {**H, "X-GCS-Seen-Mode": "LOITER"}, "no mode": {**H, "X-GCS-Seen-Age-Ms": "100"},
         "too old": seen("LOITER", 2501), "minutes old": seen("LOITER", 600000), "infinite": seen("LOITER", "inf"), "not a number": seen("LOITER", "abc"),
         "empty age": seen("LOITER", ""), "another mode": seen("AUTO", 100), "lower case": seen("loiter", 100)}


@pytest.mark.parametrize("path,body", GUARDED, ids=lambda x: str(x))
def test_stale_view_refused(client, connect, path, body):
    v = connect()
    for view, headers in STALE.items():
        assert refusal(post(client, F + path, body, headers), 409) and v.sent == [], view


@pytest.mark.parametrize("path,body", GUARDED, ids=lambda x: str(x))
def test_view_of_2500_ms_is_still_fresh(client, connect, path, body):
    v = connect(armed=path == "goto", alt=20 if path == "goto" else 0)
    assert post(client, F + path, body, seen("LOITER", 2500)).status_code == 200 and v.sent


def test_view_of_unknown_age(client, connect):
    v = connect(mode="GUIDED")
    assert post(client, F + "goto", {"lat": 40.001, "lon": 30, "alt": 20}, seen("GUIDED", "NaN")).status_code == 409 and v.sent == []


SAFE = ["RTL", "LAND", "BRAKE", "SMART_RTL", "LOITER", "ALT_HOLD", "POSHOLD"]


@pytest.mark.parametrize("mode", SAFE)
def test_rescue_modes_work_from_any_view(client, connect, mode):
    v = connect(mode="AUTO", armed=True, alt=30)
    for view, headers in STALE.items():
        v.sent.clear()
        assert post(client, F + "mode", {"mode": mode}, headers).status_code == 200, view
        assert [args(m)[:2] for m in v.commands(176)] == [[1, MODES[mode]]], view


@pytest.mark.parametrize("view", STALE)
def test_disarm_and_emergency_stop_work_from_any_view(client, connect, view):
    v = connect(armed=True)
    assert post(client, F + "arm", {"arm": False}, STALE[view]).status_code == 200
    v.armed = True; v.beat()
    assert post(client, F + "emergency-stop", {"confirm": "STOP MOTORS"}, STALE[view]).status_code == 200
    assert [args(m)[:2] for m in v.sent] == [[0, 0], [0, 21196]]


# ------------------------------------------------------------------ flight mode
@pytest.mark.parametrize("name", sorted(MODES))
def test_every_mode(client, connect, name):
    v = connect(mode="STABILIZE" if name != "STABILIZE" else "LOITER")
    assert post(client, F + "mode", {"mode": name}).status_code == 200
    assert len(v.sent) == 1 and v.sent[0].command == 176
    assert args(v.sent[0]) == [M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, MODES[name], 0, 0, 0, 0, 0]
    assert client.get("/api/flight", headers=H).json()["mode"] == name


@pytest.mark.parametrize("name,number", [("RTL", 6), ("LAND", 9), ("LOITER", 5), ("GUIDED", 4), ("AUTO", 3), ("STABILIZE", 0), ("ALT_HOLD", 2), ("BRAKE", 17)])
def test_copter_mode_numbers(client, connect, name, number):
    """ArduCopter Mode::Number (ArduCopter/mode.h)"""
    v = connect(mode="ACRO")
    post(client, F + "mode", {"mode": name})
    assert args(v.sent[0])[1] == number


@pytest.mark.parametrize("name,number", [("RTL", 11), ("LOITER", 12), ("GUIDED", 15), ("AUTO", 10), ("MANUAL", 0), ("FBWA", 5), ("QLOITER", 19), ("QLAND", 20), ("QRTL", 21)])
def test_plane_mode_numbers(client, clock, connect, name, number):
    """ArduPlane Mode::Number (ArduPlane/mode.h): the same names have other numbers than on a copter."""
    v = connect()
    v.type, v.mode = 1, 2
    v.beat()
    assert post(client, F + "mode", {"mode": name}).status_code == 200 and args(v.sent[0])[1] == number


@pytest.mark.parametrize("name", ["", "rtl", "RTL ", "FBWA", "QLAND", "QRTL", "6", "NOPE", "x" * 5000])
def test_unknown_mode(client, connect, name):
    v = connect()
    r = post(client, F + "mode", {"mode": name})
    assert r.status_code == 409 and "Unknown mode" in r.json()["detail"] and v.sent == []


@pytest.mark.parametrize("body", [{}, {"mode": None}, {"mode": 6}, {"mode": ["RTL"]}])
def test_mode_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, F + "mode", body).status_code == 422 and v.sent == []


def test_acknowledged_mode_that_does_not_change(client, connect):
    v = connect()
    v.obey_mode = False
    r = post(client, F + "mode", {"mode": "RTL"})
    assert r.status_code == 409 and "RTL" in r.json()["detail"] and "LOITER" in r.json()["detail"]


def test_mode_can_be_changed_while_parameters_load(client, connect):
    """RTL must work right after a reconnection in flight."""
    v = connect(armed=True, mode="AUTO")
    VEHICLE.params_loading = True
    assert post(client, F + "mode", {"mode": "RTL"}).status_code == 200 and len(v.commands(176)) == 1


# ------------------------------------------------------------------ arm / disarm / emergency stop
@pytest.mark.parametrize("arm", [True, False])
def test_arm_and_disarm_are_never_forced(client, connect, arm):
    v = connect(armed=not arm)
    assert post(client, F + "arm", {"arm": arm}).status_code == 200
    assert [(m.command, args(m)) for m in v.sent] == [(400, [1.0 if arm else 0.0, 0, 0, 0, 0, 0, 0])]
    assert VEHICLE.armed is arm


@pytest.mark.parametrize("arm", [True, False])
@pytest.mark.parametrize("result,name", RESULTS.items())
def test_arming_refused_by_the_vehicle(client, connect, arm, result, name):
    v = connect(armed=not arm)
    v.results[400] = result
    r = post(client, F + "arm", {"arm": arm})
    assert r.status_code == 409 and name in r.text and len(v.sent) == 1 and VEHICLE.armed is not arm


@pytest.mark.parametrize("body", [{}, {"arm": 1}, {"arm": "true"}, {"arm": None}, {"arm": 0}, {"arm": [True]}])
def test_arm_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, F + "arm", body).status_code == 422 and v.sent == []


def test_loading_parameters_blocks_arming_not_disarming(client, connect):
    v = connect()
    VEHICLE.params_loading = True
    r = post(client, F + "arm", {"arm": True})
    assert refusal(r, 409) and LOADING in r.text and v.sent == []
    assert post(client, F + "arm", {"arm": False}).status_code == 200 and args(v.sent[0])[:2] == [0, 0]


@pytest.mark.parametrize("phrase", ["", "stop motors", "STOP MOTORS ", " STOP MOTORS", "STOP  MOTORS", "STOP", "STOP MOTORS!", "STOP\tMOTORS", "true", "ＳＴＯＰ MOTORS"])
def test_emergency_stop_needs_the_exact_phrase(client, connect, phrase):
    v = connect(armed=True, alt=30)
    assert refusal(post(client, F + "emergency-stop", {"confirm": phrase}), 422) and v.sent == []


@pytest.mark.parametrize("body", [{"confirm": True}, {"confirm": None}, {"confirm": 1}, {"confirm": ["STOP MOTORS"]}])
def test_emergency_stop_with_wrong_types(client, connect, body):
    v = connect(armed=True)
    assert post(client, F + "emergency-stop", body).status_code == 422 and v.sent == []


def test_emergency_stop_without_a_body(client, connect):
    v = connect(armed=True)
    assert post(client, F + "emergency-stop", {}).status_code == 422 and v.sent == []


@pytest.mark.parametrize("mode", ["AUTO", "RTL", "LOITER", "STABILIZE"])
@pytest.mark.parametrize("loading", [False, True])
def test_emergency_stop(client, connect, mode, loading):
    v = connect(armed=True, mode=mode, alt=30)
    VEHICLE.params_loading = loading
    assert post(client, F + "emergency-stop", {"confirm": "STOP MOTORS"}).status_code == 200
    assert [(m.command, args(m)) for m in v.sent] == [(400, [0, 21196, 0, 0, 0, 0, 0])]
    assert VEHICLE.armed is False


@pytest.mark.parametrize("result", [None, 4])
def test_failed_emergency_stop_is_reported(client, connect, result):
    v = connect(armed=True)
    v.results[400] = result
    assert post(client, F + "emergency-stop", {"confirm": "STOP MOTORS"}).status_code == 409 and VEHICLE.armed


# ------------------------------------------------------------------ takeoff
def test_takeoff_from_the_ground(client, connect):
    v = connect()
    t = []
    v.on_message = lambda m: t.append(v.clock.now)
    assert post(client, F + "takeoff", {"alt": 12.5}).status_code == 200
    assert [(m.command, args(m)) for m in v.sent] == [(176, [1, 4, 0, 0, 0, 0, 0]), (400, [1, 0, 0, 0, 0, 0, 0]), (22, [0, 0, 0, 0, 0, 0, 12.5])]
    assert t[2] - t[1] >= 2.0            # ArduCopter ignores a takeoff during ARMING_DELAY_SEC


def test_takeoff_when_already_armed_in_guided(client, connect):
    v = connect(mode="GUIDED", armed=True)
    v.clock.now += 3; v.beat()
    assert post(client, F + "takeoff", {"alt": 10}).status_code == 200
    assert [m.command for m in v.sent] == [22] and sum(v.clock.slept) == 0


@pytest.mark.parametrize("mode", ["RTL", "AUTO", "GUIDED"])
def test_takeoff_in_the_air_does_not_end_the_rtl(client, connect, mode):
    """The change to GUIDED would come first and stop the return or the mission; only then would the vehicle refuse the takeoff."""
    v = connect(mode=mode, armed=True)
    v.flying = True; v.beat()
    r = post(client, F + "takeoff", {"alt": 10})
    assert r.status_code == 409 and "already flying" in r.json()["detail"] and v.sent == []


@pytest.mark.parametrize("cmd,sent", [(176, [176]), (400, [176, 400]), (22, [176, 400, 22])])
@pytest.mark.parametrize("result", [4, None])
def test_takeoff_stops_at_the_first_failure(client, connect, cmd, sent, result):
    v = connect()
    v.results[cmd] = result
    assert post(client, F + "takeoff", {"alt": 10}).status_code == 409 and list(dict.fromkeys(m.command for m in v.sent)) == sent


FENCE = {**PARAMS, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 7.0, "FENCE_ALT_MAX": 60.0}


@pytest.mark.parametrize("params,alt,ask", [
    (PARAMS, 1, False), (PARAMS, 120, False), (PARAMS, 120.1, True), (PARAMS, 5000, True), (FENCE, 60, False), (FENCE, 60.1, True), (FENCE, 100, True),
    ({**FENCE, "FENCE_TYPE": 1.0}, 61, True), ({**FENCE, "FENCE_TYPE": 6.0}, 61, False), ({**FENCE, "FENCE_TYPE": 6.0}, 121, True),        # bit 0 = altitude
    ({**FENCE, "FENCE_ENABLE": 0.0}, 61, False), ({**FENCE, "FENCE_ALT_MAX": 200.0}, 150, False), ({**FENCE, "FENCE_ALT_MAX": 200.0}, 201, True)])
def test_takeoff_altitude_limit(client, connect, params, alt, ask):
    v = connect(params=params)
    r = post(client, F + "takeoff", {"alt": alt})
    if ask:
        assert need_confirm(r) and v.sent == []
        r = post(client, F + "takeoff", {"alt": alt, "confirm": True})
    assert r.status_code == 200 and args(v.commands(22)[0])[6] == pytest.approx(alt)


@pytest.mark.parametrize("above_sea,alt,ask", [(40, 39, False), (40, 41, True), (-5, 2, True)])
def test_altitude_limit_that_is_counted_from_sea_level(client, connect, above_sea, alt, ask):
    """AC_Fence.cpp: FENCE_ALT_MAX_TP 0 = above sea level. 60 m above home was no question although the vehicle turned round at 40 m."""
    v = connect(params=PARAMS)
    v.beat()
    home = main.FLIGHT.home["alt"]
    VEHICLE.params.update(FENCE_ENABLE=1.0, FENCE_TYPE=1.0, FENCE_ALT_MAX_TP=0.0, FENCE_ALT_MAX=home + above_sea if home + above_sea > 0 else 1.0)
    assert bool(need_confirm(post(client, F + "takeoff", {"alt": alt}))) is ask


@pytest.mark.parametrize("path,body", [("arm", {"arm": True}), ("takeoff", {"alt": 10}), ("mission/start", {})])
def test_arming_with_an_incomplete_parameter_list_is_asked(client, connect, path, body):
    v = connect()
    VEHICLE.param_count += 1
    assert need_confirm(post(client, F + path, body)) and v.sent == []
    assert post(client, F + path, {**body, "confirm": True}).status_code == 200 and v.commands(400)


def test_disarming_with_an_incomplete_parameter_list_is_not_asked(client, connect):
    v = connect(armed=True)
    VEHICLE.param_count += 1
    assert post(client, F + "arm", {"arm": False}).status_code == 200 and v.commands(400)


@pytest.mark.parametrize("alt", ["0", "0.99", "-10", "NaN", "Infinity", "-Infinity"])
def test_takeoff_altitude_impossible(client, connect, alt):
    v = connect()
    assert refusal(raw(client, F + "takeoff", f'{{"alt": {alt}, "confirm": true}}'), 422) and v.sent == []


@pytest.mark.parametrize("body", [{"alt": "10"}, {"alt": None}, {"alt": True}, {"alt": 10, "confirm": "yes"}, {"alt": 10, "confirm": 1}])
def test_takeoff_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, F + "takeoff", body).status_code == 422 and v.sent == []


def test_takeoff_waits_for_the_parameters(client, connect):
    v = connect(mode="GUIDED", armed=True)
    VEHICLE.params_loading = True
    r = post(client, F + "takeoff", {"alt": 10, "confirm": True})
    assert refusal(r, 409) and LOADING in r.text and v.sent == []


# ------------------------------------------------------------------ speed
AIRSPEEDS = {**PARAMS, "AIRSPEED_MIN": 12.0, "AIRSPEED_MAX": 25.0}


@pytest.mark.parametrize("speed,ok", [(12, True), (25, True), (11.9, False), (25.1, False), (0, False), (-3, False)])
def test_airspeed_limits_of_a_plane(client, connect, speed, ok):
    v = connect(params=AIRSPEEDS, type_=1, mode="GUIDED", armed=True, alt=50)
    r = post(client, F + "speed", {"speed": speed})
    assert r.status_code == (200 if ok else 422) and len(v.sent) == ok
    if ok:
        assert args(v.sent[0])[:3] == [0, speed, -1]
    elif speed > 0:
        assert "between 12 and 25 m/s" in r.text


def test_speed_of_a_copter(client, connect):
    v = connect(mode="GUIDED", armed=True, alt=20)
    assert post(client, F + "speed", {"speed": 3.5}).status_code == 200
    assert (v.sent[0].command, args(v.sent[0])[:3]) == (178, [1, 3.5, -1])


# ------------------------------------------------------------------ home at the place of the vehicle
def test_home_here(client, connect):
    v = connect(mode="LOITER", armed=True, alt=15)
    v.flying = True
    v.beat()
    assert post(client, F + "command", {"command": 179, "params": [1]}).status_code == 200
    m = v.sent[0]
    assert (m.get_type(), m.param1, m.x, m.y, m.z, m.frame) == ("COMMAND_INT", 0, 400000000, 300000000, 938, 0)       # the altitude of home, not of the vehicle


# ------------------------------------------------------------------ fly to a point
@pytest.mark.parametrize("lat,lon,alt", [(40.0012345, 30.0023456, 25.5), (39.9987654, 29.9987654, 1), (40.0, 30.0, 100)])
@pytest.mark.parametrize("sign_lat,sign_lon", [(1, 1), (-1, 1), (1, -1), (-1, -1)])
def test_goto_message(client, connect, lat, lon, alt, sign_lat, sign_lon):
    v = connect(mode="GUIDED", armed=True, pos=(sign_lat * 40.0, sign_lon * 30.0), alt=20)
    lat, lon = lat * sign_lat, lon * sign_lon
    assert post(client, F + "goto", {"lat": lat, "lon": lon, "alt": alt}).status_code == 200
    assert len(v.sent) == 1
    m = v.sent[0]
    assert (m.get_type(), m.command, m.target_system, m.target_component) == ("COMMAND_INT", 192, 1, 1)
    assert m.frame == 6                                                     # MAV_FRAME_GLOBAL_RELATIVE_ALT_INT: above home, not above sea
    assert abs(m.x - lat * 1e7) <= 1 and abs(m.y - lon * 1e7) <= 1 and m.z == alt


def test_goto_that_the_vehicle_refuses(client, connect):
    """With FENCE_AUTOENABLE the fence is on although FENCE_ENABLE is 0, and a polygon is not known here at all."""
    v = connect(mode="GUIDED", armed=True, alt=20)
    v.results[192] = 4
    r = post(client, F + "goto", {"lat": 40.001, "lon": 30, "alt": 20})
    assert r.status_code == 409 and "refused" in r.json()["detail"] and FLIGHT.state(False)["aim_alt"] is None


def test_goto_switches_to_guided_first(client, connect):
    v = connect(mode="LOITER", armed=True, alt=20)
    assert post(client, F + "goto", {"lat": 40.001, "lon": 30, "alt": 20}).status_code == 200
    assert [m.get_type() for m in v.sent] == ["COMMAND_LONG", "COMMAND_INT"] and args(v.sent[0])[:2] == [1, 4]


@pytest.mark.parametrize("result", [4, None])
def test_goto_without_guided_mode(client, connect, result):
    v = connect(mode="LOITER", armed=True)
    v.results[176] = result
    assert post(client, F + "goto", {"lat": 40.001, "lon": 30, "alt": 20}).status_code == 409
    assert v.got("COMMAND_INT") == []


@pytest.mark.parametrize("metres,ask", [(999, False), (1001, True), (8000, True)])
@pytest.mark.parametrize("direction", ["north", "south", "east", "west"])
def test_goto_distance(client, connect, metres, ask, direction):
    v = connect(mode="GUIDED", armed=True, alt=20)
    d = metres * M_LAT * (1 if direction in ("north", "east") else -1)
    lat, lon = (40 + d, 30) if direction in ("north", "south") else (40, 30 + d / math.cos(math.radians(40)))
    body = {"lat": lat, "lon": lon, "alt": 20}
    r = post(client, F + "goto", body)
    if ask:
        assert need_confirm(r) and v.sent == []
        r = post(client, F + "goto", {**body, "confirm": True})
    assert r.status_code == 200 and len(v.sent) == 1


@pytest.mark.parametrize("lat,lon,alt", [("91", "30", "20"), ("-90.1", "30", "20"), ("40", "180.1", "20"), ("40", "-181", "20"), ("0", "0", "20"),
                                         ("NaN", "30", "20"), ("40", "NaN", "20"), ("40", "Infinity", "20"), ("40", "30", "NaN"), ("40", "30", "Infinity"),
                                         ("40", "30", "0"), ("40", "30", "0.9"), ("40", "30", "-5")])
def test_goto_impossible_target(client, connect, lat, lon, alt):
    v = connect(mode="GUIDED", armed=True)
    assert refusal(raw(client, F + "goto", f'{{"lat": {lat}, "lon": {lon}, "alt": {alt}, "confirm": true}}'), 422) and v.sent == []


@pytest.mark.parametrize("body", [{}, {"lat": 40, "lon": 30}, {"lat": "40", "lon": 30, "alt": 20}, {"lat": 40, "lon": None, "alt": 20},
                                  {"lat": 40, "lon": 30, "alt": 20, "confirm": "true"}, {"lat": True, "lon": 30, "alt": 20}])
def test_goto_with_wrong_types(client, connect, body):
    v = connect(mode="GUIDED", armed=True)
    assert post(client, F + "goto", body).status_code == 422 and v.sent == []


@pytest.mark.parametrize("params,alt", [(FENCE, 100), (PARAMS, 9000)])
def test_goto_altitude_above_the_limit(client, connect, params, alt):
    v = connect(mode="GUIDED", armed=True, params=params)
    assert need_confirm(post(client, F + "goto", {"lat": 40.001, "lon": 30, "alt": alt})) and v.sent == []


# ------------------------------------------------------------------ start of the mission, target waypoint
@pytest.mark.parametrize("armed,sent", [(False, [(176, [1, 4]), (400, [1, 0]), (176, [1, 3]), (300, [0, 0])]), (True, [(176, [1, 3]), (300, [0, 0])])])
def test_mission_start(client, connect, armed, sent):
    v = connect(armed=armed)
    assert post(client, F + "mission/start").status_code == 200
    assert [(m.command, args(m)[:2]) for m in v.sent] == sent and FLIGHT.mode == "AUTO"


@pytest.mark.parametrize("cmd,sent", [(176, [176]), (400, [176, 400]), (300, [176, 400, 176, 300])])
def test_mission_start_stops_at_the_first_failure(client, connect, cmd, sent):
    v = connect()
    v.results[cmd] = 4
    assert post(client, F + "mission/start").status_code == 409 and [m.command for m in v.sent] == sent


def test_mission_start_does_not_arm_while_parameters_load(client, connect):
    v = connect()
    VEHICLE.params_loading = True
    assert post(client, F + "mission/start").status_code == 409 and v.commands(400) == []


@pytest.mark.parametrize("total,seq,ok", [(5, 1, True), (5, 4, True), (5, 5, True), (5, 6, False), (5, 0, False), (5, -1, False), (None, 3, True),
                                          (None, 0, False), (1, 1, True), (0, 1, False), (65535, 3, True)])
def test_target_waypoint(client, connect, total, seq, ok):
    v = connect(mode="AUTO", armed=True)
    if total is not None:
        FLIGHT.raw["MISSION_CURRENT"] = {"seq": 1, "total": total}
    r = post(client, F + "mission/current", {"seq": seq})
    if ok:
        assert r.status_code == 200 and [(m.get_type(), m.seq) for m in v.sent] == [("MISSION_SET_CURRENT", seq)]
    else:
        assert refusal(r, 422) and v.sent == []


def test_mission_can_start_right_after_writing(client, connect):
    """The vehicle reports the length of its mission only once a second."""
    v = connect()
    FLIGHT.raw["MISSION_CURRENT"] = {"seq": 0, "total": 0}
    assert post(client, F + "mission/start").status_code == 409 and v.commands(400) == []
    items = [{"command": 22, "lat": 0, "lon": 0, "alt": 10}, {"command": 16, "lat": HOME[0], "lon": HOME[1], "alt": 10}]
    assert post(client, F + "mission", {"items": items}).status_code == 200
    assert FLIGHT.raw["MISSION_CURRENT"]["total"] == 2
    assert post(client, F + "mission/start").status_code == 200
    v.armed = False; v.beat()
    assert client.request("DELETE", F + "mission", headers=seen()).status_code == 200
    assert post(client, F + "mission/start").status_code == 409


def test_target_waypoint_not_confirmed(client, connect):
    v = connect(mode="AUTO", armed=True)
    v.silent.add("MISSION_SET_CURRENT")
    r = post(client, F + "mission/current", {"seq": 3})
    assert r.status_code == 409 and "3" in r.json()["detail"]


@pytest.mark.parametrize("body", [{}, {"seq": "1"}, {"seq": 1.5}, {"seq": None}, {"seq": True}])
def test_target_waypoint_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, F + "mission/current", body).status_code == 422 and v.sent == []


# ------------------------------------------------------------------ the picture on the flight screen
def flight(c):
    r = c.get("/api/flight", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_flight_state_without_a_vehicle(client):
    st = flight(client)
    assert st["connected"] is False and st["armed"] is False and st["mode"] is None and st["telemetry"] == {} and st["signing"] is None
    assert st["heartbeat_suspended"] is False and st["params_complete"] is False and st["gcs_failsafe"] is None and st["link_age_s"] is None
    assert st["observers"] is None and st["replay"] is None and st["simulated"] is False and st["traffic"] is None


def test_flight_state(client, connect):
    v = connect(armed=True, mode="AUTO", alt=30)
    v.clock.now += 1.5
    st = flight(client)
    assert (st["connected"], st["armed"], st["mode"], st["autopilot"], st["firmware"]) == (True, True, "AUTO", "ArduCopter", "4.6.3")
    assert (st["telemetry"]["lat"], st["telemetry"]["lon"], st["telemetry"]["alt"], st["telemetry"]["home_dist"]) == (*HOME, 30, 0)
    assert st["link_age_s"] == 1.5 and st["params_complete"] is True and st["operator_present"] is True and st["heartbeat_suspended"] is False
    assert set(st["modes"]) == set(MODES) - {"POSITION", "OF_LOITER", "RATE_ACRO", "AUTOROTATE"} and v.sent == []       # ArduPilot: "No such mode"


def test_flight_state_of_a_silent_vehicle(client, connect):
    v = connect(armed=True)
    v.clock.now += 5.1
    st = flight(client)
    assert st["connected"] is False and st["link_age_s"] == 5.1 and st["armed"] is True and v.sent == []


def test_flight_state_reports_that_the_heartbeat_has_stopped(client, connect, monkeypatch):
    connect()
    monkeypatch.setattr(main.PRESENCE, "_last", None)
    st = client.get("/api/flight?observer=1", headers=H).json()
    assert st["operator_present"] is False and st["heartbeat_suspended"] is True


def test_no_heartbeat_warning_without_a_vehicle(client, monkeypatch):
    monkeypatch.setattr(main.PRESENCE, "_last", None)
    assert client.get("/api/flight?observer=1", headers=H).json()["heartbeat_suspended"] is False


@pytest.mark.parametrize("params,want", [
    ({}, None), ({"FS_GCS_ENABLE": 0.0, "SYSID_MYGCS": 254.0}, (False, 254, True)), ({"FS_GCS_ENABLE": 1.0, "SYSID_MYGCS": 255.0}, (True, 255, False)),
    ({"FS_GCS_ENABLE": 1.0, "SYSID_MYGCS": 254.0}, (True, 254, True)), ({"FS_GCS_ENABLE": 5.0, "MAV_GCS_SYSID": 254.0}, (True, 254, True)),
    ({"FS_GCS_ENABL": 1.0, "SYSID_MYGCS": 254.0}, (True, 254, True)), ({"FS_GCS_ENABLE": 1.0}, (True, None, False)),
    ({"FS_GCS_ENABLE": 1.0, "MAV_GCS_SYSID": 250.0, "MAV_GCS_SYSID_HI": 255.0}, (True, 250, True, 255)),
    ({"FS_GCS_ENABLE": 1.0, "MAV_GCS_SYSID": 250.0, "MAV_GCS_SYSID_HI": 254.0}, (True, 250, True, 254)),
    ({"FS_GCS_ENABLE": 1.0, "MAV_GCS_SYSID": 250.0, "MAV_GCS_SYSID_HI": 253.0}, (True, 250, False, 253)),
    ({"FS_GCS_ENABLE": 1.0, "MAV_GCS_SYSID": 255.0, "MAV_GCS_SYSID_HI": 254.0}, (True, 255, False)),       # below the first: no range
    ({"FS_GCS_ENABLE": 1.0, "MAV_GCS_SYSID": 254.0, "MAV_GCS_SYSID_HI": 0.0}, (True, 254, True))])
def test_gcs_failsafe_watches_this_ground_station(client, connect, params, want):
    connect(params={"X": 1.0, **params})
    got = flight(client)["gcs_failsafe"]
    assert got == (None if want is None else {"enabled": want[0], "watched_sysid": want[1], "watches_us": want[2], "our_sysid": 254,
                                              "watched_last": want[3] if len(want) > 3 else want[1] or 0})


def test_flight_state_names_the_vehicle_and_the_others(client, connect, monkeypatch):
    connect()
    monkeypatch.setattr(VEHICLE, "other_vehicles", {3: VEHICLE.last_heartbeat, 2: VEHICLE.last_heartbeat})
    st = flight(client)
    assert (st["system_id"], st["other_vehicles"]) == (1, [2, 3])


@pytest.mark.parametrize("change", ["loading", "missing", "none"])
def test_incomplete_parameters_are_reported(client, connect, change):
    connect()
    if change == "loading":
        VEHICLE.params_loading = True
    elif change == "missing":
        VEHICLE.params.pop("WPNAV_SPEED")
    else:
        VEHICLE.param_count = 0
    assert flight(client)["params_complete"] is False


def test_number_of_observers(client, connect):
    connect()
    DOOR.open(serve=False)
    assert flight(client)["observers"] == 0
    DOOR.join("192.168.1.9", DOOR.code, "x")
    assert flight(client)["observers"] == 1


def test_traffic_only_when_switched_on(client, connect):
    connect()
    assert flight(client)["traffic"] is None
    SETTINGS.force(adsb=True)
    assert flight(client)["traffic"] == {"aircraft": [], "receiving": False}


def test_streams_are_requested_when_telemetry_has_stopped(client, connect):
    v = connect()
    FLIGHT._streams_for = None
    flight(client)
    asked = {m.param1: m.param2 for m in v.commands(511)}
    assert len(v.sent) == len(v.commands(511)) and asked[30] == int(1e6 / 15) and asked[33] == 200_000 and 1 in asked and 24 in asked
    v.sent.clear()
    flight(client)
    assert v.sent == []                      # not again on every poll


@pytest.mark.parametrize("path", ["/api/flight", "/api/flight/status"])
def test_nan_in_the_telemetry_does_not_blind_the_operator(client, connect, path):
    v = connect(armed=True, alt=30)
    v.reply("attitude", 1000, math.nan, 0.1, 0.1, 0, 0, 0)
    assert client.get(path, headers=H).status_code == 200


def test_status_values(client, connect):
    v = connect()
    v.reply("vfr_hud", 11.5, 12.5, 90, 42, 100, -0.5)
    st = client.get("/api/flight/status", headers=H).json()
    assert st["VFR_HUD.airspeed"] == 11.5 and st["VFR_HUD.throttle"] == 42 and st["HEARTBEAT.custom_mode"] == 5


def test_command_list_for_the_mission_editor(client):
    cmds = client.get("/api/flight/commands").json()
    assert cmds["16"]["name"] == "WAYPOINT" and cmds["16"]["pos"] is True and cmds["20"]["pos"] is False and cmds["178"]["params"]["p2"] == "Speed (m/s)"
    enum = M.enums["MAV_CMD"]
    alias = {"PAYLOAD_PLACE": 94}
    for number, c in cmds.items():
        assert enum[int(number)].name.endswith(c["name"]) or alias.get(c["name"]) == int(number), (number, c["name"])
    tr = client.get("/api/flight/commands", headers={"X-GCS-Lang": "tr"}).json()
    assert tr["178"]["params"]["p2"] != "Speed (m/s)" and tr["178"]["name"] == cmds["178"]["name"]
