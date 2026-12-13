"""RT-01: the generic /api/flight/command endpoint must NOT be a bypass of the
flight-safety guards enforced by the dedicated endpoints.

These assert the SECURE behaviour, so they FAIL against the current deny-list
(app/safety.py check_command) and pass once the command path is tightened.
Uses the fast TestClient + fakes.fake_vehicle harness (no live SITL).
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from fakes import fake_vehicle

H = {"X-GCS-Request": "1"}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def _post(c, path, body=None, headers=None):
    return c.post(path, json=body or {}, headers={**H, **(headers or {})})


def test_rt01_arm_via_raw_command_blocked_while_params_loading(client):
    """RT-01: ARM (400,p1=1) through /api/flight/command must honour the
    params-loading guard, exactly like /api/flight/arm does."""
    with fake_vehicle(loading=True, mode="GUIDED") as mav:
        assert _post(client, "/api/flight/arm", {"arm": True}).status_code == 409
        r = _post(client, "/api/flight/command", {"command": 400, "params": [1]})
        assert r.status_code != 200, "raw COMPONENT_ARM_DISARM armed while params loading"
        assert 400 not in mav.commands(), "ARM command reached the vehicle"


def test_rt01_arm_via_raw_command_respects_stale_view(client):
    """RT-01: ARM through the generic endpoint must honour the stale-view guard."""
    stale = {"X-GCS-Seen-Mode": "RTL", "X-GCS-Seen-Age-Ms": "9000"}
    with fake_vehicle(armed=False, mode="AUTO") as mav:
        assert _post(client, "/api/flight/arm", {"arm": True}, stale).status_code == 409
        r = _post(client, "/api/flight/command", {"command": 400, "params": [1]}, stale)
        assert r.status_code != 200, "raw ARM accepted with a stale operator view"
        assert 400 not in mav.commands()


@pytest.mark.parametrize("cmd,params,why", [
    (22, [0, 0, 0, 0, 0, 0, 9999], "NAV_TAKEOFF ignores alt/fence limit — use /api/flight/takeoff"),
    (192, [0, 0, 0, 0, 41.0, 30.0, 100], "DO_REPOSITION ~111km ignores goto distance confirm"),
    (185, [1], "DO_FLIGHTTERMINATION crashes the vehicle, bypassing emergency-stop phrase"),
    (208, [1], "DO_PARACHUTE release, bypassing emergency-stop phrase"),
])
def test_rt01_dangerous_commands_rejected(client, cmd, params, why):
    """RT-01: commands that crash/relocate/launch the vehicle must not pass the
    generic command endpoint unguarded."""
    with fake_vehicle(armed=True, mode="GUIDED", alt=30) as mav:
        r = _post(client, "/api/flight/command", {"command": cmd, "params": params})
        assert r.status_code != 200, why
        assert cmd not in mav.commands(), f"{why}: command reached the vehicle"


def test_rt01_motor_test_rejected_in_flight(client):
    """RT-01: DO_MOTOR_TEST (209) must not spin motors while the vehicle is armed/flying."""
    with fake_vehicle(armed=True, mode="GUIDED", alt=30) as mav:
        r = _post(client, "/api/flight/command", {"command": 209, "params": [1, 1, 50, 2, 0]})
        assert r.status_code != 200, "DO_MOTOR_TEST accepted while armed"
        assert 209 not in mav.commands()
