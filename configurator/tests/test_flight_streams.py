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
                        hooks=[], vehicle_type=2)
    f = flight.Flight(v)
    f.mav = v.conn.mav
    return f


def attitude(boot_ms):
    return SimpleNamespace(get_type=lambda: "ATTITUDE", to_dict=dict, roll=0.0, pitch=0.0, yaw=0.0, time_boot_ms=boot_ms)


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
