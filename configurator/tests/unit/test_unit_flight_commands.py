"""app/flight.py — commands: acknowledgement, modes, arming, takeoff, guided target, mission start, current waypoint."""
import pytest

from flight_rig import GCS, LATENCY, M, Autopilot, Rig      # before app.flight: selects MAVLink 2
from app.flight import ARMING_DELAY, FLIGHT, Flight
from app.vehicle import VEHICLE, VehicleError

SERVO, SET_MODE, ARM, TAKEOFF, START = 183, 176, 400, 22, 300
IN_PROGRESS = M.MAV_RESULT_IN_PROGRESS


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def acks(rig, *results):
    """Answers the first command with this sequence of (result, delay)."""
    todo = list(results)

    def on_send(m):
        while todo:
            r, d = todo.pop(0)
            rig.ack(m.command, r, d)
    rig.on_send = on_send


def test_the_module_instance_listens_to_the_vehicle():
    assert isinstance(FLIGHT, Flight) and FLIGHT.v is VEHICLE and FLIGHT.handle in VEHICLE.hooks


# ------------------------------------------------------------------ command(): what is sent
@pytest.mark.parametrize("params", [(), (9,), (9, 1500), (1, 2, 3, 4, 5, 6, 7), (-1.5, 0, 0.25)])
def test_parameters_keep_their_place_and_the_rest_is_zero(rig, params):
    rig.on_send = lambda m: rig.ack(m.command, comp=5)
    rig.v.target_system, rig.v.target_component = 1, 5
    assert rig.f.command(SERVO, *params) == "ok"
    (m,) = rig.sent
    assert (m.get_type(), m.command, m.target_system, m.target_component, m.confirmation) == ("COMMAND_LONG", SERVO, 1, 5, 0)
    assert [getattr(m, f"param{i}") for i in range(1, 8)] == [*params, *[0] * (7 - len(params))]


@pytest.mark.parametrize("state", ["no link", "no heartbeat"])
@pytest.mark.parametrize("call", [
    lambda f: f.command(SERVO, 1), lambda f: f.arm(True), lambda f: f.arm(False), lambda f: f.set_mode("RTL"), lambda f: f.takeoff(10),
    lambda f: f.start_mission(), lambda f: f.set_current(1), lambda f: f.clear_mission(), lambda f: f.download_mission(),
    lambda f: f.upload_mission([{"command": 16, "lat": 1, "lon": 1}])],
    ids=["command", "arm", "disarm", "mode", "takeoff", "start", "current", "clear", "download", "upload"])
def test_nothing_is_sent_without_a_vehicle(rig, state, call):
    rig.v.last_heartbeat = rig.now - 5
    if state == "no link":
        rig.v.conn = None
    with pytest.raises(VehicleError, match="not connected"):
        call(rig.f)
    assert rig.sent == []


# ------------------------------------------------------------------ command(): the answer
@pytest.mark.parametrize("result,name", [(1, "TEMPORARILY_REJECTED"), (2, "DENIED"), (3, "UNSUPPORTED"), (4, "FAILED"), (7, "COMMAND_LONG_ONLY"), (8, "COMMAND_INT_ONLY")])
def test_every_refusal_is_an_error_with_its_name(rig, result, name):
    acks(rig, (result, LATENCY))
    with pytest.raises(VehicleError, match=rf"refused \({name}\)$"):
        rig.f.command(SERVO)
    assert len(rig.sent) == 1                       # never repeated on our own after a refusal


@pytest.mark.parametrize("result", [6, 42, 255])
def test_unknown_result_is_a_refusal(rig, result):
    acks(rig, (result, LATENCY))
    with pytest.raises(VehicleError):
        rig.f.command(SERVO)


def test_refusal_tells_the_reason_of_the_vehicle(rig):
    rig.feed("STATUSTEXT", severity=2, text=b"too old")
    rig.now += 3
    for text in (b"PreArm: Compass not calibrated", b"PreArm: GPS bad"):
        rig.feed("STATUSTEXT", severity=2, text=text)
    acks(rig, (4, LATENCY))
    with pytest.raises(VehicleError) as e:
        rig.f.command(ARM, 1)
    assert "PreArm: Compass not calibrated | PreArm: GPS bad" in str(e.value) and "too old" not in str(e.value)


def test_refusal_shows_at_most_three_reasons(rig):
    for i in range(5):
        rig.feed("STATUSTEXT", text=f"reason{i}".encode())
    acks(rig, (4, LATENCY))
    with pytest.raises(VehicleError, match=r": reason2 \| reason3 \| reason4$"):
        rig.f.command(ARM, 1)


@pytest.mark.parametrize("timeout", [0.5, 3.0, 5.0])
def test_silence_is_an_error_after_the_timeout(rig, timeout):
    start = rig.now
    with pytest.raises(VehicleError, match="183: no answer"):
        rig.f.command(SERVO, timeout=timeout)
    assert rig.now - start == pytest.approx(timeout)


@pytest.mark.parametrize("delay,ok", [(2.99, True), (3.01, False)])
def test_default_timeout_is_three_seconds(rig, delay, ok):
    acks(rig, (0, delay))
    if ok:
        assert rig.f.command(SERVO) == "ok"
    else:
        with pytest.raises(VehicleError):
            rig.f.command(SERVO)


def test_acknowledgement_of_an_earlier_command_does_not_count(rig):
    rig.feed("COMMAND_ACK", command=SERVO, result=0, target_system=GCS)
    rig.now += 0.5
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(SERVO)


def test_old_refusal_does_not_hide_the_new_acceptance(rig):
    rig.feed("COMMAND_ACK", command=SERVO, result=2, target_system=GCS)
    rig.now += 0.5
    acks(rig, (0, LATENCY))
    assert rig.f.command(SERVO) == "ok"


def test_acknowledgement_of_another_command_does_not_count(rig):
    rig.on_send = lambda m: rig.ack(181, 0)
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(SERVO)


def test_acknowledgement_of_another_vehicle_does_not_count(rig):
    rig.on_send = lambda m: rig.ack(SERVO, 0, sys=2)
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(SERVO)


def test_acknowledgement_without_target_counts(rig):
    """MAVLink 1 has no target field in COMMAND_ACK; it is read as 0."""
    rig.on_send = lambda m: rig.ack(SERVO, 0, target_system=0)
    assert rig.f.command(SERVO) == "ok"


@pytest.mark.parametrize("result", [0, 4])
def test_acknowledgement_for_another_ground_station_does_not_count(rig, result):
    rig.on_send = lambda m: rig.ack(ARM, result, target_system=255)
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(ARM, 1)


@pytest.mark.parametrize("known,sender,ok", [(1, 1, True), (1, 154, False), (1, 100, False), (0, 1, True), (0, 100, False), (5, 5, True), (5, 1, False), (1, 0, True)])
def test_only_the_autopilot_component_answers(rig, known, sender, ok):
    """A gimbal or camera with the same system id acknowledges the same command."""
    rig.v.target_component = known
    rig.on_send = lambda m: rig.ack(ARM, comp=sender)
    if ok:
        assert rig.f.command(ARM, 1) == "ok"
    else:
        with pytest.raises(VehicleError, match="no answer"):
            rig.f.command(ARM, 1)


def test_acknowledgement_for_another_program_on_our_system_id_does_not_count(rig):
    rig.on_send = lambda m: rig.reply("COMMAND_ACK", command=ARM, target_system=GCS, target_component=1)
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(ARM, 1)


def test_duplicate_acknowledgement_is_harmless(rig):
    acks(rig, (0, 0.01), (0, 0.02))
    assert rig.f.command(SERVO) == "ok"
    rig.run_until(rig.now + 1)
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.command(SERVO)


def test_wall_clock_jump_does_not_disturb_a_command(rig):
    def on_send(m):
        rig.wall_offset -= 1e6
        rig.ack(m.command, 0, 1.0)
    rig.on_send = on_send
    assert rig.f.command(SERVO) == "ok"


# ------------------------------------------------------------------ IN_PROGRESS
def test_in_progress_then_accepted(rig):
    acks(rig, (IN_PROGRESS, 1), (0, 2.5))
    start = rig.now
    assert rig.f.command(241) == "ok"
    assert rig.now - start == pytest.approx(2.5)


@pytest.mark.parametrize("final", [1, 2, 3, 4])
def test_in_progress_then_refused(rig, final):
    acks(rig, (IN_PROGRESS, 0.1), (IN_PROGRESS, 0.5), (final, 1.0))
    with pytest.raises(VehicleError, match="refused"):
        rig.f.command(241)


def test_in_progress_without_an_end_is_not_reported_as_done(rig):
    acks(rig, (IN_PROGRESS, 0.5))
    start = rig.now
    assert rig.f.command(241, timeout=2) == "in_progress"
    assert rig.now - start == pytest.approx(2.5)          # the time starts again with the sign of life


def test_repeated_in_progress_is_not_reported_as_done(rig):
    acks(rig, *[(IN_PROGRESS, 0.4 * i) for i in range(1, 12)])
    assert rig.f.command(241, timeout=2) == "in_progress"


# ------------------------------------------------------------------ modes
@pytest.mark.parametrize("vtype,name,number", [
    (2, "STABILIZE", 0), (2, "AUTO", 3), (2, "GUIDED", 4), (2, "LOITER", 5), (2, "RTL", 6), (2, "LAND", 9), (2, "BRAKE", 17), (2, "SMART_RTL", 21),
    (13, "RTL", 6), (4, "LAND", 9), (None, "RTL", 6),
    (1, "MANUAL", 0), (1, "FBWA", 5), (1, "AUTO", 10), (1, "RTL", 11), (1, "GUIDED", 15), (1, "LOITER", 12),
    (19, "QRTL", 21), (20, "QLAND", 20), (20, "QLOITER", 19), (20, "RTL", 11), (21, "GUIDED", 15)])
def test_mode_number_is_that_of_the_vehicle_type(rig, vtype, name, number):
    ap = Autopilot(rig, mode=99)
    rig.v.vehicle_type = vtype
    rig.f.set_mode(name)
    (m,) = rig.sent
    assert (m.command, m.param1, m.param2, m.param3) == (SET_MODE, M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, number, 0)
    assert ap.mode == number and rig.f.custom_mode == number


@pytest.mark.parametrize("vtype,name", [(2, "QRTL"), (2, "FBWA"), (1, "LAND"), (1, "BRAKE"), (20, "ALT_HOLD"), (2, "rtl"), (2, ""), (2, "4"), (8, "RTL")])
def test_mode_the_vehicle_does_not_have_is_not_sent(rig, vtype, name):
    rig.v.vehicle_type = vtype
    with pytest.raises(VehicleError, match="Unknown mode"):
        rig.f.set_mode(name)
    assert rig.sent == []


def test_refused_mode_is_an_error(rig):
    Autopilot(rig, mode=5, results={SET_MODE: 4})
    with pytest.raises(VehicleError, match="refused"):
        rig.f.set_mode("AUTO")
    assert rig.f.mode == "LOITER"


@pytest.mark.parametrize("delay,ok", [(2.9, True), (3.2, False)])
def test_mode_must_appear_in_the_heartbeat(rig, delay, ok):
    rig.heartbeat(5)

    def on_send(m):
        rig.ack(m.command)
        rig.later(0.5, lambda: rig.heartbeat(5))           # still the old mode
        rig.later(delay, lambda: rig.heartbeat(6))
    rig.on_send = on_send
    if ok:
        rig.f.set_mode("RTL")
        assert rig.f.mode == "RTL"
    else:
        with pytest.raises(VehicleError, match="acknowledged RTL but the mode did not change .now LOITER"):
            rig.f.set_mode("RTL")


def test_companion_heartbeat_does_not_confirm_a_mode(rig):
    rig.heartbeat(5)

    def on_send(m):
        rig.ack(m.command)
        rig.later(0.1, lambda: rig.heartbeat(6, autopilot=8, vtype=18, comp=191))
    rig.on_send = on_send
    with pytest.raises(VehicleError, match="did not change"):
        rig.f.set_mode("RTL")


# ------------------------------------------------------------------ arm, disarm
@pytest.mark.parametrize("arm", [True, False])
def test_arm_and_disarm_are_never_forced(rig, arm):
    Autopilot(rig, armed=not arm)
    rig.f.arm(arm)
    (m,) = rig.sent
    assert (m.command, m.param1, m.param2) == (ARM, float(arm), 0)


def test_forced_disarm_passes_its_magic_number_unchanged(rig):
    Autopilot(rig, armed=True)
    assert rig.f.command(ARM, 0, 21196) == "ok"
    assert (rig.sent[0].param1, rig.sent[0].param2) == (0, 21196)


@pytest.mark.parametrize("arm", [True, False])
@pytest.mark.parametrize("result", [1, 2, 4])
def test_refused_arming_is_an_error_and_not_repeated(rig, arm, result):
    Autopilot(rig, results={ARM: result})
    with pytest.raises(VehicleError):
        rig.f.arm(arm)
    assert rig.commands() == [ARM]


@pytest.mark.parametrize("delay,ok", [(4.9, True), (5.1, False)])
def test_arming_has_five_seconds(rig, delay, ok):
    """The arming checks of the vehicle can take longer than other commands."""
    acks(rig, (0, delay))
    if ok:
        rig.f.arm(True)
        assert rig.f.acks[ARM][0] == 0
    else:
        with pytest.raises(VehicleError, match="no answer"):
            rig.f.arm(True)


# ------------------------------------------------------------------ takeoff
def _when(rig, cmd):
    return [t for m, t in zip(rig.sent, rig.sent_at) if m.command == cmd][0]


@pytest.mark.parametrize("mode,armed,expected", [
    (4, True, [TAKEOFF]), (5, True, [SET_MODE, TAKEOFF]), (4, False, [ARM, TAKEOFF]), (0, False, [SET_MODE, ARM, TAKEOFF])])
def test_takeoff_does_only_the_missing_steps_in_order(rig, mode, armed, expected):
    Autopilot(rig, mode, armed)
    rig.now += 60
    rig.v.last_heartbeat = rig.now
    rig.f.takeoff(12.5)
    assert rig.commands() == expected
    m = rig.sent[-1]
    assert [getattr(m, f"param{i}") for i in range(1, 8)] == [0, 0, 0, 0, 0, 0, 12.5]
    if ARM in expected:
        assert _when(rig, TAKEOFF) - _when(rig, ARM) >= ARMING_DELAY > 2


@pytest.mark.parametrize("since,wait", [(0, 2.3), (1, 1.3), (2.3, 0), (100, 0)])
def test_takeoff_waits_only_for_the_rest_of_the_arming_delay(rig, since, wait):
    Autopilot(rig, 4, True)
    rig.now += since
    rig.v.last_heartbeat = rig.now
    rig.f.takeoff(10)
    assert sum(rig.slept) == pytest.approx(wait, abs=1e-6) and all(s >= 0 for s in rig.slept)


def test_takeoff_uses_the_guided_number_of_a_quadplane(monkeypatch):
    rig = Rig(monkeypatch, vtype=20)
    Autopilot(rig, 19, False)
    rig.f.takeoff(30)
    assert rig.commands() == [SET_MODE, ARM, TAKEOFF] and rig.sent[0].param2 == 15


@pytest.mark.parametrize("fails,sent", [(SET_MODE, [SET_MODE]), (ARM, [SET_MODE, ARM]), (TAKEOFF, [SET_MODE, ARM, TAKEOFF])])
@pytest.mark.parametrize("how", ["refused", "silent"])
def test_takeoff_stops_at_the_first_failure(rig, fails, sent, how):
    Autopilot(rig, 0, False, results={fails: 4} if how == "refused" else None, silent=[fails] if how == "silent" else ())
    with pytest.raises(VehicleError):
        rig.f.takeoff(10)
    assert rig.commands() == sent


def test_takeoff_does_not_arm_when_guided_is_only_acknowledged(rig):
    rig.heartbeat(0)
    rig.on_send = lambda m: rig.ack(m.command)
    with pytest.raises(VehicleError, match="did not change"):
        rig.f.takeoff(10)
    assert rig.commands() == [SET_MODE]


# ------------------------------------------------------------------ goto
@pytest.mark.parametrize("lat,lon,alt", [(41.0082376, 28.9783589, 30), (-33.8688197, 151.2092955, 1), (40.6892494, -74.0445004, 119.5),
                                         (-54.8019121, -68.3029511, 0.5), (0.0001, -179.9999, 10)])
def test_guided_target_on_the_wire(rig, lat, lon, alt):
    rig.heartbeat(4, armed=True)
    rig.v.target_system, rig.v.target_component = 1, 1
    rig.f.goto(lat, lon, alt)
    (m,) = rig.sent
    assert m.get_type() == "SET_POSITION_TARGET_GLOBAL_INT" and (m.target_system, m.target_component) == (1, 1)
    assert m.lat_int == pytest.approx(lat * 1e7, abs=1.01) and m.lon_int == pytest.approx(lon * 1e7, abs=1.01)      # 1 cm
    assert m.alt == pytest.approx(alt) and m.coordinate_frame == M.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT
    assert (m.vx, m.vy, m.vz, m.afx, m.afy, m.afz, m.yaw, m.yaw_rate) == (0,) * 8


def test_guided_target_uses_the_position_and_ignores_everything_else(rig):
    """A cleared velocity bit would command "position and stand still", a set position bit would ignore the target."""
    rig.heartbeat(4)
    rig.f.goto(40, 30, 20)
    mask = rig.sent[0].type_mask
    assert mask & 0b111 == 0                              # x, y, z are used
    assert mask & 0b000111111000 == 0b000111111000        # velocity and acceleration are ignored
    assert mask & 0b110000000000 == 0b110000000000        # yaw and yaw rate are ignored
    assert mask & (1 << 9) == 0                           # not a force setpoint


def test_goto_switches_to_guided_first(rig):
    Autopilot(rig, 5, True)
    rig.f.goto(40, 30, 20)
    assert [m.get_type() for m in rig.sent] == ["COMMAND_LONG", "SET_POSITION_TARGET_GLOBAL_INT"]
    assert rig.sent[0].param2 == 4


@pytest.mark.parametrize("how", ["refused", "silent", "unchanged"])
def test_goto_sends_no_target_when_guided_is_not_reached(rig, how):
    ap = Autopilot(rig, 5, True, results={SET_MODE: 4} if how == "refused" else None, silent=[SET_MODE] if how == "silent" else ())
    if how == "unchanged":
        rig.on_send = lambda m: rig.ack(m.command)
    with pytest.raises(VehicleError):
        rig.f.goto(40, 30, 20)
    assert ap.mode == 5 and not rig.of("SET_POSITION_TARGET_GLOBAL_INT")


@pytest.mark.parametrize("state", ["no link", "no heartbeat"])
def test_goto_in_guided_without_a_vehicle_is_an_error(rig, state):
    rig.heartbeat(4, armed=True)
    rig.v.last_heartbeat = rig.now - 30
    if state == "no link":
        rig.v.conn = None
    with pytest.raises(VehicleError):
        rig.f.goto(40, 30, 20)


PLANES = [1, 19, 20, 21, 22, 23, 24, 25]


@pytest.mark.parametrize("vtype", PLANES)
def test_goto_sends_a_plane_there_with_reposition(monkeypatch, vtype):
    """ArduPlane takes only the altitude of SET_POSITION_TARGET_GLOBAL_INT (handle_set_position_target_global_int)."""
    rig = Rig(monkeypatch, vtype=vtype)
    rig.heartbeat(15, armed=True)
    rig.f.mode = "GUIDED"                                # pymavlink has no mode table for the reserved types
    rig.on_send = lambda m: rig.ack(m.command)
    rig.f.goto(-33.8688197, 151.2092955, 50.5)
    (m,) = rig.sent
    assert (m.get_type(), m.command, m.frame, m.target_system, m.target_component) == ("COMMAND_INT", 192, 6, 1, 1)
    assert (m.x, m.y, m.z) == (-338688197, 1512092955, 50.5)
    assert (m.param1, m.param2, m.param3, m.param4) == (-1, 0, 0, 0)       # speed, radius and direction of the vehicle


def test_goto_brings_a_plane_to_guided_first(monkeypatch):
    rig = Rig(monkeypatch, vtype=20)
    Autopilot(rig, 19, True)
    rig.f.goto(40, 30, 50)
    assert [(m.get_type(), m.command) for m in rig.sent] == [("COMMAND_LONG", SET_MODE), ("COMMAND_INT", 192)]


@pytest.mark.parametrize("answer", [None, 2, 4])
def test_plane_that_does_not_take_the_target_is_reported(monkeypatch, answer):
    rig = Rig(monkeypatch, vtype=1)
    rig.heartbeat(15, armed=True)
    if answer:
        rig.on_send = lambda m: rig.ack(m.command, answer)
    with pytest.raises(VehicleError):
        rig.f.goto(40, 30, 50)
    assert len(rig.sent) == 1


# ------------------------------------------------------------------ mission start
@pytest.mark.parametrize("vtype,guided,auto", [(2, 4, 3), (1, 15, 10), (20, 15, 10)])
def test_start_on_the_ground_arms_in_guided_then_auto(monkeypatch, vtype, guided, auto):
    rig = Rig(monkeypatch, vtype=vtype)
    Autopilot(rig, 0, False)
    rig.f.start_mission()
    assert [(m.command, m.param1, m.param2) for m in rig.sent] == [(SET_MODE, 1, guided), (ARM, 1, 0), (SET_MODE, 1, auto), (START, 0, 0)]


def test_start_in_the_air_does_not_arm_or_pass_through_guided(rig):
    Autopilot(rig, 5, True)
    rig.f.start_mission()
    assert [(m.command, m.param2) for m in rig.sent] == [(SET_MODE, 3), (START, 0)]


@pytest.mark.parametrize("fails,sent", [(SET_MODE, [SET_MODE]), (ARM, [SET_MODE, ARM]), (START, [SET_MODE, ARM, SET_MODE, START])])
def test_start_stops_at_the_first_failure(rig, fails, sent):
    Autopilot(rig, 0, False, results={fails: 4})
    with pytest.raises(VehicleError):
        rig.f.start_mission()
    assert rig.commands() == sent


def test_start_without_a_mission_does_not_arm(rig):
    Autopilot(rig, 0, False)
    rig.f.raw["MISSION_CURRENT"] = {"seq": 0, "total": 0}
    with pytest.raises(VehicleError, match="no mission"):
        rig.f.start_mission()
    assert rig.commands() == []


def test_start_disarms_again_when_auto_is_refused(rig, monkeypatch):
    Autopilot(rig, 0, False)
    real = rig.f.set_mode

    def set_mode(name):
        if name == "AUTO":
            raise VehicleError("refused")
        real(name)
    monkeypatch.setattr(rig.f, "set_mode", set_mode)
    with pytest.raises(VehicleError, match="refused"):
        rig.f.start_mission()
    assert [(m.command, m.param1) for m in rig.sent] == [(SET_MODE, 1), (ARM, 1), (ARM, 0)] and not rig.v.armed


@pytest.mark.parametrize("status,alt,flying", [(3, 0, False), (4, 0.5, True), (5, 30, True), (6, 30, True), (5, 0.3, False), (5, None, False)])
def test_flying(rig, status, alt, flying):
    rig.v.armed = True
    rig.f.t.update(system_status=status, alt=alt)
    assert rig.f.flying() is flying
    rig.v.armed = False
    assert rig.f.flying() is False


# ------------------------------------------------------------------ current waypoint
@pytest.mark.parametrize("seq", [0, 1, 7, 700])
def test_set_current(rig, seq):
    rig.on_send = lambda m: rig.reply("MISSION_CURRENT", 1.0, seq=m.seq)
    rig.f.set_current(seq)
    (m,) = rig.sent
    assert (m.get_type(), m.target_system, m.target_component, m.seq) == ("MISSION_SET_CURRENT", 1, 1, seq)
    assert rig.f.t["wp_current"] == seq


@pytest.mark.parametrize("answer", [None, 2])
def test_set_current_needs_the_confirmation_of_the_vehicle(rig, answer):
    rig.feed("MISSION_CURRENT", seq=2)
    if answer:
        rig.on_send = lambda m: rig.reply("MISSION_CURRENT", seq=answer)
    start = rig.now
    with pytest.raises(VehicleError, match="WP 5"):
        rig.f.set_current(5)
    assert rig.now - start == pytest.approx(3)


def test_set_current_waits_through_the_old_waypoint(rig):
    def on_send(m):
        rig.reply("MISSION_CURRENT", 0.5, seq=2)
        rig.reply("MISSION_CURRENT", 1.5, seq=5)
    rig.on_send = on_send
    start = rig.now
    rig.f.set_current(5)
    assert rig.now - start == pytest.approx(1.5)
