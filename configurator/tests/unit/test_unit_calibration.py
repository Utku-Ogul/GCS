"""Accelerometer and compass calibration: what the vehicle reports, per compass, and nothing left over from the run before."""
import pytest

from flight_rig import M, Rig
from app.vehicle import VehicleError

CAL, POS, START, ACCEPT, CANCEL = 241, 42429, 42424, 42425, 42426
ACCEL = (0, 0, 0, 0, 1, 0, 0)
INTERVAL = M.MAV_CMD_SET_MESSAGE_INTERVAL
PROGRESS, REPORT = M.MAVLINK_MSG_ID_MAG_CAL_PROGRESS, M.MAVLINK_MSG_ID_MAG_CAL_REPORT


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    r.on_send = lambda m: m.get_type() == "COMMAND_LONG" and m.command != INTERVAL and r.ack(m.command)
    return r


def asks(rig, pos, **kw):
    rig.feed("COMMAND_LONG", command=POS, param1=float(pos), **kw)


def progress(rig, n, pct, attempt=1, mask=3, **kw):
    rig.feed("MAG_CAL_PROGRESS", compass_id=n, cal_mask=mask, cal_status=2, attempt=attempt, completion_pct=pct, **kw)


def report(rig, n, status=4, mask=3, fitness=5.5, saved=1):
    rig.feed("MAG_CAL_REPORT", compass_id=n, cal_mask=mask, cal_status=status, autosaved=saved, fitness=fitness)


def compass(rig):
    return {c["id"]: (c["pct"], c["result"]) for c in rig.f.calibration()["compass"]}


# ------------------------------------------------------------------ accelerometer
def test_nothing_before_a_calibration(rig):
    assert rig.f.state(False)["calibration"] == {"accel": {"position": None, "result": None}, "compass": [], "compass_started": False}


def test_every_position_is_passed_on(rig):
    """After the first one ArduPilot sends no text any more, only the number."""
    rig.f.calibrate(CAL, *ACCEL)
    for pos in range(1, 7):
        asks(rig, pos)
        assert rig.f.calibration()["accel"] == {"position": pos, "result": None}
        rig._sleep(3)
    asks(rig, 16777215)
    assert rig.f.calibration()["accel"] == {"position": None, "result": "success"}
    asks(rig, 16777216)
    assert rig.f.calibration()["accel"] == {"position": None, "result": "failed"}


def test_start_while_it_is_running_is_refused_with_the_way_out(rig):
    """ArduPilot answers ACCEPTED and goes on with the old run: the operator would press 'Level' and be refused."""
    asks(rig, 3)
    with pytest.raises(VehicleError, match="still running.*reboot"):
        rig.f.calibrate(CAL, *ACCEL)
    assert rig.sent == []
    rig.f.calibrate(CAL, 1, 0, 0, 0, 0, 0, 0)                   # gyro: another calibration
    rig._sleep(11)                                              # the vehicle was rebooted: it does not ask any more
    rig.f.calibrate(CAL, *ACCEL)
    assert len(rig.of("COMMAND_LONG")) == 2


def test_old_result_is_gone_at_a_new_start(rig):
    asks(rig, 16777216)
    rig.f.calibrate(CAL, *ACCEL)
    assert rig.f.calibration()["accel"]["result"] is None


def test_a_refused_start_keeps_the_result(rig):
    asks(rig, 16777215)
    rig.on_send = lambda m: rig.ack(m.command, 4)
    with pytest.raises(VehicleError):
        rig.f.calibrate(CAL, *ACCEL)
    assert rig.f.calibration()["accel"]["result"] == "success"


@pytest.mark.parametrize("kw", [{"comp": 154}, {"sys": 2}])
def test_positions_from_others_do_not_count(rig, kw):
    asks(rig, 2, **kw)
    assert rig.f.calibration()["accel"]["position"] is None


# ------------------------------------------------------------------ compass
def test_each_compass_has_its_own_state(rig):
    rig.f.calibrate(START, 0, 1, 1, 0, 0)
    rig._sleep(1.5)
    progress(rig, 0, 41)
    progress(rig, 1, 12, attempt=3)
    report(rig, 0)
    state = rig.f.calibration()
    assert compass(rig) == {0: (100, 4), 1: (12, None)} and state["compass_started"]
    assert state["compass"][1]["attempt"] == 3 and state["compass"][0]["saved"] is True and state["compass"][0]["fitness"] == 5.5
    report(rig, 1, status=5, fitness=float("nan"))
    assert compass(rig)[1] == (100, 5) and rig.f.calibration()["compass"][1]["fitness"] is None
    assert rig.f.calibration()["compass_started"] is False


@pytest.mark.parametrize("cmd", [CANCEL, START])
def test_old_values_are_gone_after_cancel_and_at_a_new_start(rig, cmd):
    rig.f.calibrate(START)
    rig._sleep(1.5)
    progress(rig, 0, 60)
    report(rig, 1)
    rig.f.calibrate(cmd)
    progress(rig, 0, 61)                                        # was still on its way
    report(rig, 1)
    assert compass(rig) == {}
    rig._sleep(1.5)
    progress(rig, 0, 2)
    assert compass(rig) == {0: (2, None)}


def test_accept_does_not_end_a_running_calibration(rig):
    progress(rig, 0, 13)
    with pytest.raises(VehicleError, match="still running"):
        rig.f.calibrate(ACCEPT, 0)
    assert rig.sent == []
    report(rig, 0)
    assert rig.f.calibrate(ACCEPT, 0) == "ok"


def intervals(rig):
    return [(int(m.param1), int(m.param2)) for m in rig.of("COMMAND_LONG") if m.command == INTERVAL and m.param1 in (PROGRESS, REPORT)]


def test_progress_and_result_are_requested_because_a_copter_does_not_send_them(rig):
    rig.feed("ATTITUDE", time_boot_ms=1000)
    rig.f.ensure_streams()
    rig.feed("ATTITUDE", time_boot_ms=1100)
    rig.f.ensure_streams()
    assert intervals(rig) == []
    rig.f.calibrate(START)
    rig.f.ensure_streams()
    assert sorted(intervals(rig)) == [(PROGRESS, 500000), (REPORT, 1000000)]
    for _i in range(40):                                        # the request was lost: asked for again
        rig._sleep(0.5)
        rig.feed("ATTITUDE", time_boot_ms=2000 + _i * 500)
        rig.f.ensure_streams()
    assert intervals(rig).count((PROGRESS, 500000)) > 1
    progress(rig, 0, 50, mask=1)
    report(rig, 0, mask=1)
    n = len(intervals(rig))
    for _i in range(100):
        rig._sleep(1)
        rig.feed("ATTITUDE", time_boot_ms=30000 + _i * 1000)
        rig.f.ensure_streams()
    assert len(intervals(rig)) == n, "it has ended"


def test_a_new_connection_starts_empty(rig):
    asks(rig, 4)
    progress(rig, 0, 5)
    rig.f.reset()
    assert rig.f.calibration() == {"accel": {"position": None, "result": None}, "compass": [], "compass_started": False}
