"""app/flight.py — commands: acknowledgement, modes, arming, takeoff, guided target, mission start, current waypoint."""
import pytest

from flight_rig import GCS, LATENCY, M, Autopilot, MissionStore, Rig      # before app.flight: selects MAVLink 2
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
    lambda f: f.command(SERVO, 1), lambda f: f.arm(True), lambda f: f.set_mode("AUTO"), lambda f: f.takeoff(10),
    lambda f: f.start_mission(), lambda f: f.set_current(1), lambda f: f.clear_mission(), lambda f: f.download_mission(),
    lambda f: f.upload_mission([{"command": 16, "lat": 1, "lon": 1}])],
    ids=["command", "arm", "mode", "takeoff", "start", "current", "clear", "download", "upload"])
def test_nothing_is_sent_without_a_vehicle(rig, state, call):
    rig.v.last_heartbeat = rig.now - 5
    if state == "no link":
        rig.v.conn = None
    with pytest.raises(VehicleError, match="not connected"):
        call(rig.f)
    assert rig.sent == []


@pytest.mark.parametrize("call,cmd", [(lambda f: f.set_mode("RTL"), SET_MODE), (lambda f: f.arm(False), ARM)], ids=["RTL", "disarm"])
def test_rtl_and_disarm_are_tried_when_no_heartbeat_arrives(rig, call, cmd):
    """The way to the vehicle may still work when the way back does not."""
    rig.v.last_heartbeat = rig.now - 60
    with pytest.raises(VehicleError):
        call(rig.f)
    assert len(rig.sent) > 1 and {m.command for m in rig.sent} == {cmd}


def test_a_mode_that_changed_counts_although_every_answer_got_lost(rig):
    rig.on_send = lambda m: rig.heartbeat(6)
    rig.f.set_mode("RTL")
    assert rig.f.mode == "RTL"


@pytest.mark.parametrize("force", [False, True])
def test_a_disarm_that_worked_counts_although_every_answer_got_lost(rig, force):
    rig.heartbeat(armed=True)
    rig.on_send = lambda m: rig.heartbeat(armed=False)
    rig.f.arm(False, force)
    assert not rig.v.armed


def test_a_disarm_that_is_only_acknowledged_is_an_error(rig):
    rig.heartbeat(armed=True)
    rig.on_send = lambda m: rig.ack(m.command)
    with pytest.raises(VehicleError, match="still ARMED"):
        rig.f.arm(False)
    assert rig.commands() == [ARM] * 2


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
    """ArduPilot sends the answer first and the reason after it. A text from before the command is about something else."""
    rig.feed("STATUSTEXT", severity=2, text=b"from before")
    acks(rig, (4, LATENCY))
    for k, text in enumerate((b"PreArm: Compass not calibrated", b"PreArm: GPS bad")):
        rig.later(0.1 + k / 20, lambda text=text: rig.feed("STATUSTEXT", severity=2, text=text))
    with pytest.raises(VehicleError) as e:
        rig.f.command(ARM, 1)
    assert str(e.value).endswith(": PreArm: Compass not calibrated | PreArm: GPS bad")


def test_refusal_without_a_reason_is_reported_soon(rig):
    rig.feed("STATUSTEXT", severity=2, text=b"from before")
    acks(rig, (4, LATENCY))
    start = rig.now
    with pytest.raises(VehicleError, match=r"\(FAILED\)$"):
        rig.f.command(ARM, 1)
    assert rig.now - start < 1


@pytest.mark.parametrize("text,shown", [("ServoRelayEvent: Channel 12 is already in use", True), ("EKF3 IMU0 origin set", False), ("Field Elevation Set: 938m", False),
                                        ("GPS 1: detected u-blox", False), ("AHRS: EKF3 active", False), ("Arming motors", False)])
def test_texts_of_the_startup_are_no_reason(rig, text, shown):
    """They come in the same second and were shown as the reason of the refusal."""
    acks(rig, (4, 0.05))
    rig.later(0.2, lambda: rig.feed("STATUSTEXT", severity=6, text=text.encode()))
    with pytest.raises(VehicleError) as e:
        rig.f.command(SERVO, 12, 1500)
    assert (text in str(e.value)) is shown


@pytest.mark.parametrize("mode,text", [(0, "only in Guided and Auto, now it is in STABILIZE"), (5, "now it is in LOITER"), (4, "refused")])
def test_speed_in_a_mode_that_has_none(rig, mode, text):
    rig.heartbeat(mode=mode, armed=True)
    acks(rig, (4, 0.05))
    with pytest.raises(VehicleError, match=text):
        rig.f.change_speed(5)
    assert rig.f._speed is None


CAL, POSITION, COMPASS = 241, 42429, 42424


def test_gyro_calibration_waits_for_the_answer(rig):
    """While the vehicle moves ArduPilot measures for 30 s and then says FAILED; after 3 s "no answer" was shown."""
    acks(rig, (4, 31.0))
    with pytest.raises(VehicleError, match="refused"):
        rig.f.calibrate(CAL, 1, 0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("goes_on", [True, False])
def test_position_is_taken_although_the_answer_got_lost(rig, goes_on):
    ask = lambda n: rig.feed("COMMAND_LONG", command=POSITION, param1=n, target_system=GCS)      # noqa: E731
    ask(2)
    for k in range(1, 6):
        rig.later(k, lambda: ask(3 if goes_on else 2))
    if goes_on:
        assert rig.f.calibrate(POSITION, 2) == "ok"
    else:
        with pytest.raises(VehicleError, match="no answer"):
            rig.f.calibrate(POSITION, 2)


def test_compass_calibration_that_needs_a_reboot_first(rig):
    """COMPASS_PRIO changed: the command is accepted, but two of three compasses do not take part."""
    acks(rig, (0, 0.05))
    rig.later(0.1, lambda: rig.feed("STATUSTEXT", severity=2, text=b"Compass cal requires reboot after priority change"))
    with pytest.raises(VehicleError, match="requires reboot"):
        rig.f.calibrate(COMPASS, 0, 1, 1, 0)


def test_an_old_text_about_a_reboot_does_not_stop_the_calibration(rig):
    rig.feed("STATUSTEXT", severity=2, text=b"Compass cal requires reboot after priority change")
    acks(rig, (0, 0.05))
    assert rig.f.calibrate(COMPASS, 0, 1, 1, 0) == "ok"


@pytest.mark.parametrize("force,name", [(True, "EMERGENCY STOP"), (False, "DISARM")])
def test_a_stop_without_an_answer_says_that_it_may_have_worked(rig, force, name):
    rig.heartbeat(mode=5, armed=True)
    with pytest.raises(VehicleError, match=f"{name} was sent, .* may have received it or not"):
        rig.f.arm(False, force)


def test_start_mission_does_not_say_started_after_a_stop(rig):
    """The AUTO command was lost, meanwhile the operator pressed EMERGENCY STOP."""
    rig.heartbeat(mode=4, armed=False)
    def on_send(m):
        if m.command == ARM and m.param1 == 1:
            rig.ack(ARM)
            rig.later(0.1, lambda: rig.heartbeat(mode=4, armed=True))
        elif m.command == SET_MODE and m.param2 == 3:
            rig.on_send = lambda m: (rig.ack(ARM), rig.later(0.1, lambda: rig.heartbeat(mode=4, armed=False))) if m.command == ARM else None
            rig.later(1.2, lambda: rig.f._new_order())
        else:
            rig.ack(m.command)
    rig.on_send = on_send
    with pytest.raises(VehicleError, match="newer command"):
        rig.f.start_mission()
    assert START not in rig.commands()


def test_a_remark_beside_the_reason_is_left_out(rig):
    acks(rig, (4, LATENCY))
    rig.later(0.05, lambda: rig.feed("STATUSTEXT", severity=6, text=b"EKF3 IMU0 is using GPS"))
    rig.later(0.2, lambda: rig.feed("STATUSTEXT", severity=2, text=b"Arm: Throttle too high"))
    with pytest.raises(VehicleError, match=": Arm: Throttle too high$"):
        rig.f.command(ARM, 1)


def test_refusal_shows_at_most_three_reasons(rig):
    acks(rig, (4, LATENCY))
    for i in range(5):
        rig.later(0.1, lambda i=i: rig.feed("STATUSTEXT", text=f"reason{i}".encode()))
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
    assert list(dict.fromkeys(rig.commands())) == sent             # mode and arm are repeated until they are answered


@pytest.mark.parametrize("mode", ["LOITER", "RTL", "LAND"])
def test_takeoff_is_not_sent_when_the_mode_changed_during_the_wait(rig, monkeypatch, mode):
    Autopilot(rig, 4, False)
    rig.f.mode = "GUIDED"
    monkeypatch.setattr("app.flight.time.sleep", lambda s: setattr(rig.f, "mode", mode))
    with pytest.raises(VehicleError, match=mode):
        rig.f.takeoff(10)
    assert TAKEOFF not in rig.commands()


def test_takeoff_does_not_arm_when_guided_is_only_acknowledged(rig):
    rig.heartbeat(0)
    rig.on_send = lambda m: rig.ack(m.command)
    with pytest.raises(VehicleError, match="did not change"):
        rig.f.takeoff(10)
    assert rig.commands() == [SET_MODE] * 2


# ------------------------------------------------------------------ goto
@pytest.mark.parametrize("lat,lon,alt", [(41.0082376, 28.9783589, 30), (-33.8688197, 151.2092955, 1), (40.6892494, -74.0445004, 119.5),
                                         (-54.8019121, -68.3029511, 0.5), (0.0001, -179.9999, 10)])
def test_guided_target_on_the_wire(rig, lat, lon, alt):
    rig.heartbeat(4, armed=True)
    rig.v.target_system, rig.v.target_component = 1, 1
    rig.on_send = lambda m: rig.ack(m.command)
    rig.f.goto(lat, lon, alt)
    (m,) = rig.sent
    assert (m.get_type(), m.command, m.target_system, m.target_component) == ("COMMAND_INT", 192, 1, 1)
    assert (m.x, m.y) == (round(lat * 1e7), round(lon * 1e7))                       # 1 cm
    assert m.z == pytest.approx(alt) and m.frame == M.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT
    assert (m.param1, m.param2, m.param3, m.param4) == (-1, 0, 0, 0)               # speed of the vehicle, no change of the mode by itself


@pytest.mark.parametrize("vtype", [2, 1, 20])
@pytest.mark.parametrize("answer", [1, 2, 4])
def test_a_refused_target_is_reported_and_not_remembered(monkeypatch, vtype, answer):
    """Outside its fence: the vehicle stayed or went on to the old target, and the screen said "flying to target"."""
    rig = Rig(monkeypatch, vtype=vtype)
    Autopilot(rig, 4 if vtype == 2 else 15, True, results={192: answer})
    rig.later(0.1, lambda: rig.feed("STATUSTEXT", severity=2, text=b"Destination outside fence"))
    with pytest.raises(VehicleError, match="Destination outside fence"):
        rig.f.goto(40, 30, 20)
    assert rig.f.state(False)["aim_alt"] is None


@pytest.mark.parametrize("armed,status,alt,ok", [(False, 3, 0, False), (True, 3, 0, False), (True, 4, 0, True), (True, 4, 20, True), (True, 3, 20, True),
                                                 (True, 5, 20, True)])
def test_no_target_for_a_vehicle_on_the_ground(rig, armed, status, alt, ok):
    ap = Autopilot(rig, 5, armed)
    rig.heartbeat(5, armed, system_status=status)
    rig.feed("GLOBAL_POSITION_INT", lat=400000000, lon=300000000, relative_alt=alt * 1000)
    if ok:
        rig.f.goto(40, 30, 20)
        return
    with pytest.raises(VehicleError, match="take off first"):
        rig.f.goto(40, 30, 20)
    assert rig.sent == [] and ap.mode == 5


def test_goto_switches_to_guided_first(rig):
    Autopilot(rig, 5, True)
    rig.f.goto(40, 30, 20)
    assert [m.get_type() for m in rig.sent] == ["COMMAND_LONG", "COMMAND_INT"]
    assert rig.sent[0].param2 == 4


# ------------------------------------------------------------------ target of the mission
START = 300


@pytest.mark.parametrize("vtype,mode,armed,state,restart,starts", [
    (2, 3, True, 5, 0, True), (2, 3, True, 2, 0, True), (2, 3, True, 3, 0, False), (2, 3, True, 4, 0, False), (2, 3, False, 2, 0, False),
    (2, 5, True, 5, 0, False), (1, 10, True, 5, 0, False), (2, 3, True, 5, 1, True)])
def test_a_copter_at_the_end_of_its_mission_flies_the_chosen_item(monkeypatch, vtype, mode, armed, state, restart, starts):
    """It hovered in AUTO: "Go to this WP" was confirmed, and nothing happened."""
    rig = Rig(monkeypatch, vtype=vtype)
    ap = Autopilot(rig, mode, armed)
    rig.v.params = {"MIS_RESTART": float(restart)}

    def answer(m):
        if m.get_type() == "MISSION_SET_CURRENT":
            rig.reply("MISSION_CURRENT", seq=m.seq, total=6, mission_state=2 if state == 5 else state)
        else:
            ap(m)
    rig.on_send = answer
    rig.f.set_current(3)
    assert rig.commands() == ([START] if starts else [])
    assert len(rig.of("MISSION_SET_CURRENT")) == (2 if restart else 1)          # with MIS_RESTART the start goes back to the first item


# ------------------------------------------------------------------ speed
SPEED = 178


@pytest.mark.parametrize("vtype,mode,kind", [(2, 4, 1), (13, 4, 1), (1, 15, 0), (20, 15, 0)])
def test_speed_type(monkeypatch, vtype, mode, kind):
    """For ArduPlane type 1 is only the lowest ground speed: it did not fly slower."""
    rig = Rig(monkeypatch, vtype=vtype)
    Autopilot(rig, mode, True)
    rig.f.change_speed(7.5)
    (m,) = rig.sent
    assert (m.command, m.param1, m.param2, m.param3) == (SPEED, kind, 7.5, -1)


def speeds(rig):
    return [m.param2 for m in rig.of("COMMAND_LONG") if m.command == SPEED]


def test_the_speed_of_a_copter_holds_for_the_next_target(rig):
    """ArduCopter takes its own speed again with the first target after a takeoff or a change of the mode."""
    ap = Autopilot(rig, 4, True)
    rig.f.goto(40, 30, 20)
    assert speeds(rig) == []
    rig.f.change_speed(3)
    rig.f.goto(40.001, 30, 20)
    assert speeds(rig) == [3, 3] and [m.command for m in rig.sent][-2:] == [192, SPEED]
    rig.f.set_mode("LOITER")
    rig.f.goto(40, 30, 20)
    assert speeds(rig) == [3, 3, 3]
    ap.armed = False
    rig.heartbeat(4, False)
    rig.heartbeat(4, True)
    rig.f.goto(40, 30, 20)
    assert speeds(rig) == [3, 3, 3]                       # another flight


def test_a_refused_speed_is_not_kept(rig):
    Autopilot(rig, 4, True, results={SPEED: 4})
    with pytest.raises(VehicleError):
        rig.f.change_speed(3)
    rig.f.goto(40, 30, 20)
    assert speeds(rig) == [3]


# ------------------------------------------------------------------ home at the place of the vehicle
def test_home_here_in_flight_keeps_its_altitude(rig):
    """With the altitude of the vehicle all altitudes counted from up there: "5 m" was 20 m above the field."""
    Autopilot(rig, 5, True)
    rig.heartbeat(5, True, system_status=4)
    rig.feed("GLOBAL_POSITION_INT", lat=400012345, lon=300023456, relative_alt=15000, alt=953000)
    rig.feed("HOME_POSITION", latitude=400000000, longitude=300000000, altitude=938000)
    rig.f.set_home_here()
    (m,) = rig.sent
    assert (m.get_type(), m.command, m.param1, m.x, m.y, m.z, m.frame) == ("COMMAND_INT", 179, 0, 400012345, 300023456, 938, M.MAV_FRAME_GLOBAL)


def test_home_here_in_flight_needs_home_and_position(rig):
    Autopilot(rig, 5, True)
    rig.heartbeat(5, True, system_status=4)
    rig.feed("GLOBAL_POSITION_INT", lat=400012345, lon=300023456, relative_alt=15000)
    with pytest.raises(VehicleError, match="not known"):
        rig.f.set_home_here()
    rig.feed("HOME_POSITION", latitude=0, longitude=0, altitude=0)             # before the first position ArduPilot says 0/0
    with pytest.raises(VehicleError, match="not known"):
        rig.f.set_home_here()
    assert rig.sent == []


def test_home_here_on_the_ground_takes_the_place_of_the_vehicle(rig):
    Autopilot(rig, 5, False)
    rig.f.set_home_here()
    (m,) = rig.sent
    assert (m.get_type(), m.command, m.param1) == ("COMMAND_LONG", 179, 1)


@pytest.mark.parametrize("how", ["refused", "silent", "unchanged"])
def test_goto_sends_no_target_when_guided_is_not_reached(rig, how):
    ap = Autopilot(rig, 5, True, results={SET_MODE: 4} if how == "refused" else None, silent=[SET_MODE] if how == "silent" else ())
    if how == "unchanged":
        rig.on_send = lambda m: rig.ack(m.command)
    with pytest.raises(VehicleError):
        rig.f.goto(40, 30, 20)
    assert ap.mode == 5 and not rig.of("COMMAND_INT")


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
    assert {m.command for m in rig.sent} == {192} and (answer is None or len(rig.sent) == 1)


# ------------------------------------------------------------------ mission start
@pytest.mark.parametrize("vtype,guided,auto", [(2, 4, 3), (1, 15, 10), (20, 15, 10)])
def test_start_on_the_ground_arms_in_guided_then_auto(monkeypatch, vtype, guided, auto):
    rig = Rig(monkeypatch, vtype=vtype)
    Autopilot(rig, 0, False)
    rig.feed("MISSION_CURRENT", seq=1, total=9)
    rig.f.start_mission()
    assert [(m.command, m.param1, m.param2) for m in rig.sent] == [(SET_MODE, 1, guided), (ARM, 1, 0), (SET_MODE, 1, auto), (START, 0, 0)]


def _steps(rig):
    return [("item", m.seq) if m.get_type() == "MISSION_SET_CURRENT" else m.command for m in rig.sent]


@pytest.mark.parametrize("vtype", [1, 20])
@pytest.mark.parametrize("current", [5, None])
def test_a_plane_mission_starts_at_its_beginning(monkeypatch, vtype, current):
    """Found by flying a mission that ends with LAND twice: the second time the plane was armed in AUTO at the landing, without a takeoff."""
    rig = Rig(monkeypatch, vtype=vtype)
    Autopilot(rig, 10, False)
    if current is not None:
        rig.feed("MISSION_CURRENT", seq=current, total=9)
    rig.f.start_mission()
    assert _steps(rig) == [SET_MODE, ("item", 0), ARM, SET_MODE, START]


def test_a_plane_starts_at_the_item_the_operator_chose_for_this_flight(monkeypatch):
    rig = Rig(monkeypatch, vtype=1)
    plane = Autopilot(rig, 10, False)
    rig.feed("MISSION_CURRENT", seq=5, total=9)
    rig.f.set_current(3)
    rig.f.start_mission()
    assert ("item", 0) not in _steps(rig)
    rig.feed("MISSION_CURRENT", seq=5, total=9)
    plane.armed = False
    rig.heartbeat(10, False)
    rig.sent.clear()
    rig.f.start_mission()                                # the next flight
    assert ("item", 0) in _steps(rig)


def test_a_new_mission_starts_at_its_beginning_whatever_was_chosen_before(monkeypatch):
    rig = Rig(monkeypatch, vtype=1)
    Autopilot(rig, 10, False)
    rig.f.set_current(3)
    MissionStore(rig)
    rig.f.upload_mission([{"command": 16, "lat": 40, "lon": 30, "alt": 30}])
    Autopilot(rig, 10, False)
    rig.sent.clear()
    rig.f.start_mission()
    assert _steps(rig)[1] == ("item", 0)


def test_a_plane_is_not_armed_when_its_mission_cannot_be_reset(monkeypatch):
    rig = Rig(monkeypatch, vtype=1)
    plane = Autopilot(rig, 10, False)
    rig.feed("MISSION_CURRENT", seq=5, total=9)
    rig.on_send = lambda m: None if m.get_type() == "MISSION_SET_CURRENT" else plane(m)
    with pytest.raises(VehicleError):
        rig.f.start_mission()
    assert ARM not in _steps(rig) and not plane.armed


def test_a_copter_is_not_touched(rig):
    Autopilot(rig, 0, False)
    rig.feed("MISSION_CURRENT", seq=5, total=9)
    rig.f.start_mission()
    assert _steps(rig) == [SET_MODE, ARM, SET_MODE, START]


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

    def set_mode(name, **kw):
        if name == "AUTO":
            raise VehicleError("refused")
        real(name, **kw)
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
