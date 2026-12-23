"""app/flight.py — the newest order of the operator wins: a takeoff, a mission start or a target that is still on its way ends.
Found by flying: "Take off" over a bad link, EMERGENCY STOP one second later, "Motors stopped" — and then the vehicle armed itself."""
import pytest

from flight_rig import M, Autopilot, Rig      # before app.flight: selects MAVLink 2
from app.vehicle import VehicleError

SET_MODE, ARM, TAKEOFF, START, REPOSITION = 176, 400, 22, 300, 192
STABILIZE, AUTO, GUIDED, LOITER, RTL = 0, 3, 4, 5, 6


class LossyAutopilot(Autopilot):
    """Loses everything of one kind (command, first parameter; None: any) until `until`."""
    lost = ()

    def __call__(self, m):
        for cmd, p1, until in self.lost:
            if m.get_type() in ("COMMAND_LONG", "COMMAND_INT") and m.command == cmd and p1 in (None, m.param1) and self.rig.now < until:
                return
        super().__call__(m)


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def lossy(rig, *lost, mode=STABILIZE, armed=False):
    a = LossyAutopilot(rig, mode, armed)
    a.lost = [(cmd, p1, rig.now + s) for cmd, p1, s in lost]
    return a


def meanwhile(rig, delay, order):
    """The operator gives another order while the first one is still running; its result is kept."""
    out = []

    def go():
        try:
            order(rig.f)
            out.append("ok")
        except VehicleError as e:
            out.append(str(e))
    rig.later(delay, go)
    return out


SEQUENCES = {"takeoff": lambda f: f.takeoff(10), "mission": lambda f: f.start_mission(), "target": lambda f: f.goto(40.0, 30.0, 20.0)}
STOPS = {"emergency stop": lambda f: f.arm(False, True), "disarm": lambda f: f.arm(False)}


@pytest.mark.parametrize("when", [0.2, 1.2, 1.9, 2.4, 3.0, 4.0])
@pytest.mark.parametrize("stop", STOPS)
@pytest.mark.parametrize("sequence", ["takeoff", "mission"])
def test_nothing_arms_the_vehicle_after_a_stop(rig, sequence, stop, when):
    copter = lossy(rig, (SET_MODE, None, 1.7), (ARM, 1, 2.6))
    said = meanwhile(rig, when, STOPS[stop])
    try:
        SEQUENCES[sequence](rig.f)
    except VehicleError:                       # without an error it was finished before the stop
        pass
    rig.run_until(rig.now + 30)
    assert said == ["ok"] and not copter.armed and not rig.v.armed
    stopped = min(i for i, m in enumerate(rig.sent) if m.command == ARM and m.param1 == 0)
    assert {m.command for m in rig.sent[stopped:] if (m.command, m.param1) != (ARM, 0)} == set()


@pytest.mark.parametrize("when", [0.2, 1.2, 2.2, 3.5])
@pytest.mark.parametrize("mode,number", [("LOITER", LOITER), ("RTL", RTL)])
@pytest.mark.parametrize("sequence", SEQUENCES)
def test_a_mode_given_meanwhile_stays(rig, sequence, mode, number, when):
    copter = lossy(rig, (SET_MODE, None, 1.0), (ARM, 1, 5.0))
    said = meanwhile(rig, when, lambda f: f.set_mode(mode))
    try:
        SEQUENCES[sequence](rig.f)
    except VehicleError:
        pass
    rig.run_until(rig.now + 30)
    assert said == ["ok"] and copter.mode == number and rig.f.mode == mode
    assert not {TAKEOFF, START} & set(rig.commands())


def test_a_target_is_not_sent_after_a_newer_mode(rig):
    lossy(rig, (SET_MODE, None, 1.0))
    meanwhile(rig, 1.2, lambda f: f.set_mode("LOITER"))
    with pytest.raises(VehicleError):
        rig.f.goto(40.0, 30.0, 20.0)
    assert not rig.of("COMMAND_INT")


def test_a_second_takeoff_replaces_the_first(rig):
    copter = lossy(rig, (SET_MODE, None, 1.0))
    said = meanwhile(rig, 0.7, lambda f: f.takeoff(25))
    with pytest.raises(VehicleError, match="newer"):
        rig.f.takeoff(10)
    assert said == ["ok"] and copter.armed and [m.param7 for m in rig.sent if m.command == TAKEOFF] == [25]


@pytest.mark.parametrize("later", [lambda f: f.set_mode("LOITER"), lambda f: f.takeoff(10)], ids=["mode", "takeoff"])
def test_a_later_order_does_not_end_an_emergency_stop(rig, later):
    """Only orders of several steps end early. A stop goes on until it has arrived, whatever is pressed after it."""
    copter = lossy(rig, (ARM, 0, 1.2), mode=GUIDED, armed=True)
    meanwhile(rig, 0.3, later)
    rig.f.arm(False, True)
    assert not copter.armed


def test_a_stop_does_not_end_an_rtl(rig):
    """In flight ArduPilot refuses the plain DISARM; the RTL before it must still get through."""
    copter = lossy(rig, (SET_MODE, None, 1.2), mode=LOITER, armed=True)
    copter.results[ARM] = 4
    meanwhile(rig, 0.3, lambda f: f.arm(False))
    rig.f.set_mode("RTL")
    assert copter.mode == RTL


def test_nothing_goes_on_after_the_link_was_changed(rig):
    copter = lossy(rig, (SET_MODE, None, 1.0))
    rig.later(0.7, rig.f.reset)
    with pytest.raises(VehicleError):
        rig.f.takeoff(10)
    assert not copter.armed and ARM not in rig.commands()


# ------------------------------------------------------------------ nothing stays armed on the ground
def test_refused_takeoff_disarms_again(rig):
    copter = Autopilot(rig, STABILIZE, False, results={TAKEOFF: 4})
    with pytest.raises(VehicleError, match="refused"):
        rig.f.takeoff(10)
    assert not copter.armed and [(m.command, m.param1, m.param2) for m in rig.sent][-1] == (ARM, 0, 0)       # never forced


def test_refused_takeoff_leaves_a_vehicle_alone_that_was_armed_before(rig):
    copter = Autopilot(rig, GUIDED, True, results={TAKEOFF: 4})
    with pytest.raises(VehicleError, match="refused"):
        rig.f.takeoff(10)
    assert copter.armed and ARM not in rig.commands()


def test_takeoff_without_an_answer_is_not_disarmed(rig):
    """Only the answer may have got lost: the vehicle can be leaving the ground right now."""
    copter = Autopilot(rig, STABILIZE, False, silent={TAKEOFF})
    with pytest.raises(VehicleError, match="no answer"):
        rig.f.takeoff(10)
    assert copter.armed and [m.param1 for m in rig.sent if m.command == ARM] == [1]
