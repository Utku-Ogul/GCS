"""The safety rules seen from the HTTP interface: a refused request sends nothing to the vehicle."""
import pytest
from fastapi.testclient import TestClient

from app.flight import FLIGHT
from app.main import app
from fakes import fake_vehicle


@pytest.fixture(scope="module")
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def post(client, path, body, mode="LOITER", age="100", raw=None):
    h = {"X-GCS-Request": "1", "Content-Type": "application/json"}
    if mode is not None:
        h["X-GCS-Seen-Mode"] = mode
    if age is not None:
        h["X-GCS-Seen-Age-Ms"] = age
    return client.post(path, headers=h, **({"content": raw} if raw else {"json": body}))


FLIGHT_CALLS = {
    "arm": ("/api/flight/arm", {"arm": True}),
    "takeoff": ("/api/flight/takeoff", {"alt": 10}),
    "goto": ("/api/flight/goto", {"lat": 40.0, "lon": 30.0, "alt": 20}),
    "auto": ("/api/flight/mode", {"mode": "AUTO"}),
    "start": ("/api/flight/mission/start", {}),
    "speed": ("/api/flight/command", {"command": 178, "params": [1, 5]}),
}
BAD_VIEWS = {"none": (None, None), "no mode": (None, "0"), "no age": ("LOITER", None), "old": ("LOITER", "2501"), "other mode": ("AUTO", "0")}


@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("view", BAD_VIEWS)
@pytest.mark.parametrize("what", FLIGHT_CALLS)
def test_command_on_a_wrong_view_sends_nothing(client, what, view, armed):
    with fake_vehicle(armed=armed, alt=0) as mav:
        r = post(client, *FLIGHT_CALLS[what], *BAD_VIEWS[view])
        assert r.status_code == 409 and mav.sent == []


@pytest.mark.parametrize("what", ["arm", "takeoff", "speed"])
def test_command_while_parameters_load_sends_nothing(client, what):
    with fake_vehicle(alt=0, loading=True) as mav:
        assert post(client, *FLIGHT_CALLS[what]).status_code == 409 and mav.sent == []


@pytest.mark.parametrize("path,body,code", [
    ("/api/flight/takeoff", {"alt": 121}, 409), ("/api/flight/takeoff", {"alt": 0.5, "confirm": True}, 422),
    ("/api/flight/goto", {"lat": 40.1, "lon": 30.0, "alt": 20}, 409), ("/api/flight/goto", {"lat": 0, "lon": 0, "alt": 20, "confirm": True}, 422),
    ("/api/flight/command", {"command": 246, "params": [1]}, 409), ("/api/flight/command", {"command": 185, "params": [1]}, 403),
    ("/api/flight/command", {"command": 183, "params": [1, 1900]}, 403), ("/api/flight/command", {"command": 400, "params": [0, 21196]}, 403),
    ("/api/flight/command", {"command": 179, "params": [0, 0, 0, 0, 40.1, 30.0, 0]}, 409),
    ("/api/vehicle/param", {"name": "FRAME_CLASS", "value": 2, "confirm": True}, 409),
    ("/api/vehicle/param", {"name": "servo1_function", "value": 34, "confirm": True}, 409),
    ("/api/vehicle/param", {"name": "WPNAV_SPEED", "value": 600}, 409),
    ("/api/flight/mission", {"items": []}, 422), ("/api/flight/mission", {"items": [{"command": 16, "lat": 91, "lon": 30, "alt": 10}]}, 422),
    ("/api/flight/fence", {"items": [{"command": 5003, "lat": 40, "lon": 30, "p1": 0}]}, 422),
    ("/api/flight/fence", {"items": [{"command": 5003, "lat": 40, "lon": 30, "p1": 100}]}, 409),
    ("/api/flight/rally", {"items": [{"command": 5100, "lat": 40, "lon": 30, "alt": 0}]}, 422)])
def test_refused_in_flight_and_nothing_sent(client, path, body, code):
    with fake_vehicle(armed=True, alt=20) as mav:
        assert post(client, path, body).status_code == code and mav.sent == []


@pytest.mark.parametrize("mode", ["RTL", "LAND", "BRAKE"])
def test_safe_mode_goes_out_without_any_view(client, mode):
    with fake_vehicle(armed=True, mode="AUTO", alt=20) as mav:
        assert post(client, "/api/flight/mode", {"mode": mode}, None, None).status_code == 200
        assert mav.commands() == [176] and FLIGHT.mode == mode


def test_nan_age_does_not_take_off(client):
    with fake_vehicle(armed=True, alt=0, mode="GUIDED") as mav:
        assert post(client, "/api/flight/takeoff", {"alt": 10}, "GUIDED", "NaN").status_code == 409 and mav.sent == []


def test_forced_reboot_is_not_sent(client):
    with fake_vehicle(armed=False) as mav:
        assert post(client, "/api/flight/command", {"command": 246, "params": [1, 0, 0, 0, 0, 20190226]}).status_code == 403
        assert mav.sent == []


@pytest.mark.parametrize("params", [[], [0], [0, 0, 0, 0, 40.0]])
def test_home_without_coordinates_is_not_sent(client, params):
    with fake_vehicle(armed=True, alt=20) as mav:
        assert post(client, "/api/flight/command", {"command": 179, "params": params}).status_code == 422 and mav.sent == []


@pytest.mark.parametrize("path,raw", [("/api/flight/fence", '{"items": [{"command": 5001, "lat": 40, "lon": 30, "p1": NaN}]}'),
                                      ("/api/flight/mission", '{"items": [{"command": 16, "lat": 40, "lon": 30, "alt": 9, "p1": "x"}]}')])
def test_malformed_numbers_are_a_clean_refusal(client, path, raw):
    with fake_vehicle() as mav:
        assert post(client, path, None, raw=raw).status_code == 422 and mav.sent == []
