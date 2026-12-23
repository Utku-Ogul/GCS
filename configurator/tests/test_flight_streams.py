"""Found with the in-app simulator: after a reboot the display froze, and a takeoff right after arming was swallowed."""
import time
from types import SimpleNamespace

import pytest

from app import flight


class Mav:
    def __init__(self):
        self.asked = 0

    def command_long_send(self, *a):
        self.asked += 1


@pytest.fixture
def fl():
    v = SimpleNamespace(connected=True, url="udp", target_system=1, target_component=1, armed=False, armed_since=0.0, conn=SimpleNamespace(mav=Mav()),
                        hooks=[], vehicle_type=2, params={}, _same_link=lambda conn: None, read_again=lambda **kw: None)
    v.mav = v.conn.mav
    f = flight.Flight(v)
    f.mav = v.conn.mav
    return f


def attitude(boot_ms):
    return SimpleNamespace(get_type=lambda: "ATTITUDE", get_srcComponent=lambda: 1, to_dict=dict, roll=0.0, pitch=0.0, yaw=0.0, time_boot_ms=boot_ms)


def asked(f):
    f.mav.asked = 0
    f.ensure_streams()
    return f.mav.asked > 0


def test_streams_are_requested_once(fl):
    assert asked(fl)
    fl.handle(attitude(10_000))
    assert not asked(fl)


def test_streams_are_requested_again_after_a_reboot(fl):
    asked(fl)
    fl.handle(attitude(60_000))
    fl.handle(attitude(900))
    assert asked(fl) and not asked(fl)


def test_streams_are_requested_again_when_they_stop(fl, monkeypatch):
    asked(fl)
    fl.handle(attitude(10_000))
    now = time.monotonic()
    monkeypatch.setattr(flight.time, "monotonic", lambda: now + flight.STREAM_TIMEOUT + 1)
    assert asked(fl) and not asked(fl)             # not on every poll


@pytest.mark.parametrize("armed,since,waits", [(False, 0, True), (True, 0.5, True), (True, 60, False)])
def test_takeoff_waits_for_the_arming_delay(fl, monkeypatch, armed, since, waits):
    slept, sent = [], []
    fl.mode = "GUIDED"
    fl.v.armed, fl.v.armed_since = armed, time.monotonic() - since
    monkeypatch.setattr(fl, "command", lambda cmd, *a, **k: sent.append((cmd, sum(slept))))
    monkeypatch.setattr(flight.time, "sleep", slept.append)
    fl.takeoff(10)
    assert sent[-1][0] == 22 and (sent[-1][1] > 1.5) is waits


def test_parameters_are_read_again_after_a_reboot(monkeypatch):
    """Found while taking the README pictures: after "Reboot autopilot" on the flight screen the list stayed empty and arming stayed blocked."""
    from app.vehicle import Vehicle, VehicleError
    v, conn, tries = Vehicle(), object(), []
    v.conn = conn
    v.last_heartbeat = time.monotonic()

    def fetch():
        tries.append(1)
        if len(tries) < 3:                     # the vehicle is still booting
            raise VehicleError("incomplete")
        v.params.update(A=1.0)
        v.param_count = 1
    monkeypatch.setattr(v, "fetch_params", fetch)
    v._read_after_reboot(conn, settle=0.01, timeout=5)
    assert len(tries) == 3
    v.params.clear()
    v._read_after_reboot(object(), settle=0.01, timeout=5)      # another link was opened meanwhile: not our vehicle
    assert len(tries) == 3
