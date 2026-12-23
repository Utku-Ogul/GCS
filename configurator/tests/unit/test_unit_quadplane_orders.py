"""A QuadPlane hovers like a multicopter and flies to a target like an aeroplane. Three orders took it for one of the two:
"Change altitude" while it hovered sent it away in forward flight, "Fly here" in the middle of a takeoff began forward flight at the height
it had just then, and one that reports itself as a multicopter (Q_MAV_TYPE) got the mode numbers of ArduCopter."""
import pytest

from test_unit_api_support import (HOME, M, PARAMS, clean, client, clock, connect, need_confirm, post)  # noqa: F401

from flight_rig import Autopilot, Rig

from app.flight import FLIGHT
from app.vehicle import VEHICLE, VehicleError

SET_MODE, ARM, TAKEOFF, REPOSITION, ALTITUDE = 176, 400, 22, 192, 186
GUIDED_C, GUIDED_P, RTL_C, RTL_P, LOITER_P = 4, 15, 6, 11, 12
VTOL = 20
QUADPLANE = {**PARAMS, "Q_ENABLE": 1.0}


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def plane(monkeypatch, vtype=VTOL, mode=GUIDED_P, armed=True, **kw):
    r = Rig(monkeypatch, vtype=vtype)
    return r, Autopilot(r, mode, armed, **kw)


def param(r, name, value=1, index=0, count=900):
    r.feed("PARAM_VALUE", param_id=name.encode(), param_value=value, param_type=9, param_index=index, param_count=count)


# ------------------------------------------------------------------ change altitude
@pytest.mark.parametrize("vtype", [1, 19, 20, 21, 22])
def test_only_the_altitude_of_a_plane_changes(monkeypatch, vtype):
    r, _ap = plane(monkeypatch, vtype)
    r.feed("GLOBAL_POSITION_INT", lat=399250000, lon=328370000, relative_alt=20000)
    r.f.change_altitude(25)
    (m,) = r.sent                                         # no target: that would end the hover
    assert (m.get_type(), m.command, m.param1, m.param2) == ("COMMAND_LONG", ALTITUDE, 25, M.MAV_FRAME_GLOBAL_RELATIVE_ALT)


def test_a_plane_that_refuses_the_altitude_is_reported(monkeypatch):
    r, _ap = plane(monkeypatch, results={ALTITUDE: 2})
    with pytest.raises(VehicleError):
        r.f.change_altitude(25)


@pytest.mark.parametrize("target", [None, (40.001, 30.002)])
def test_a_copter_keeps_its_target_or_its_place(rig, target):
    Autopilot(rig, GUIDED_C, True)
    rig.feed("GLOBAL_POSITION_INT", lat=400000000, lon=300000000, relative_alt=20000)
    if target:
        rig.f.goto(*target, 20)
    rig.f.change_altitude(25)
    m = rig.sent[-1]
    lat, lon = target or (40.0, 30.0)
    assert (m.get_type(), m.command, m.z) == ("COMMAND_INT", REPOSITION, 25)
    assert (m.x, m.y) == (round(lat * 1e7), round(lon * 1e7))


def test_a_target_from_before_another_mode_is_forgotten(rig):
    Autopilot(rig, GUIDED_C, True)
    rig.feed("GLOBAL_POSITION_INT", lat=400000000, lon=300000000, relative_alt=20000)
    rig.f.goto(41, 31, 20)
    rig.heartbeat(5, True)
    rig.heartbeat(GUIDED_C, True)
    assert rig.f.state(False)["aim_alt"] is None
    rig.f.change_altitude(25)
    assert (rig.sent[-1].x, rig.sent[-1].y) == (400000000, 300000000)


@pytest.mark.parametrize("mode", [5, 3])
def test_altitude_only_in_guided(rig, mode):
    Autopilot(rig, mode, True)
    rig.feed("GLOBAL_POSITION_INT", lat=400000000, lon=300000000, relative_alt=20000)
    with pytest.raises(VehicleError, match="Guided"):
        rig.f.change_altitude(25)
    assert rig.sent == []


def test_altitude_of_a_copter_without_a_position(rig):
    Autopilot(rig, GUIDED_C, True)
    with pytest.raises(VehicleError, match="position"):
        rig.f.change_altitude(25)
    assert rig.sent == []


# ------------------------------------------------------------------ the altitude it was sent to
def test_the_ordered_altitude_is_known_while_it_climbs(rig):
    Autopilot(rig, 5)
    rig.f.takeoff(30)
    rig.feed("GLOBAL_POSITION_INT", lat=400000000, lon=300000000, relative_alt=5000)
    assert rig.f.state(False)["aim_alt"] == 30
    rig.f.goto(40.001, 30, 35)
    assert rig.f.state(False)["aim_alt"] == 35
    rig.f.change_altitude(40)
    assert rig.f.state(False)["aim_alt"] == 40
    rig.heartbeat(RTL_C, True)
    assert rig.f.state(False)["aim_alt"] is None


@pytest.mark.parametrize("silent,known", [(False, None), (True, 30)])
def test_a_refused_takeoff_leaves_no_altitude_an_unanswered_one_does(rig, silent, known):
    ap = Autopilot(rig, GUIDED_C, True, results={TAKEOFF: 4}, silent=[TAKEOFF] if silent else ())
    with pytest.raises(VehicleError):
        rig.f.takeoff(30)
    assert ap.armed and rig.f.state(False)["aim_alt"] == known


def test_after_the_landing_the_altitude_is_forgotten(rig):
    Autopilot(rig, 5)
    rig.f.takeoff(30)
    rig.heartbeat(GUIDED_C, False)
    assert rig.f.state(False)["aim_alt"] is None


# ------------------------------------------------------------------ a QuadPlane that reports itself as a multicopter
MASKED = [2, 3, 4]


@pytest.mark.parametrize("vtype", MASKED)
@pytest.mark.parametrize("how", ["parameter", "greeting"])
def test_modes_of_a_quadplane_that_reports_itself_as_a_copter(monkeypatch, vtype, how):
    r = Rig(monkeypatch, vtype=vtype)
    if how == "parameter":
        param(r, "Q_ENABLE")
    else:
        r.feed("STATUSTEXT", severity=6, text=b"ArduPlane V4.7.3 (abc)")
    ap = Autopilot(r, LOITER_P, True)
    assert r.v.kind == "plane" and r.f.mode == "LOITER"
    assert "FBWB" in r.f.state(False)["modes"] and "BRAKE" not in r.f.state(False)["modes"]
    r.f.set_mode("RTL")
    assert ap.mode == RTL_P and r.f.mode == "RTL"
    r.f.goto(40, 30, 50)
    assert ap.mode == GUIDED_P and [m.command for m in r.of("COMMAND_INT")] == [REPOSITION]


@pytest.mark.parametrize("vtype", MASKED)
def test_a_multicopter_stays_one(monkeypatch, vtype):
    r = Rig(monkeypatch, vtype=vtype)
    param(r, "FRAME_CLASS")
    r.feed("STATUSTEXT", severity=6, text=b"ArduCopter V4.7.3 (abc)")
    ap = Autopilot(r, 5, True)
    r.f.set_mode("RTL")
    assert r.v.kind == "copter" and ap.mode == RTL_C and not r.v.vtol


def test_it_stays_a_plane_while_the_list_is_read_again(monkeypatch):
    r = Rig(monkeypatch, vtype=2)
    param(r, "Q_ENABLE")
    r.v.params.clear()
    assert r.v.kind == "plane"


def test_another_vehicle_in_its_place_is_looked_at_anew(monkeypatch):
    r = Rig(monkeypatch, vtype=2)
    param(r, "Q_ENABLE")
    r.heartbeat(0, vtype=13)
    assert r.v.kind == "copter"
    r = Rig(monkeypatch, vtype=2)
    param(r, "Q_ENABLE")

    def answer(m):
        if m.get_type() == "PARAM_REQUEST_LIST":
            r.later(0.1, lambda: param(r, "FRAME_CLASS", index=0, count=1))
    r.on_send = answer
    r.v.fetch_params()                                    # a complete list without Q_ENABLE
    assert r.v.kind == "copter"


def test_the_question_does_not_wait_for_the_whole_list(monkeypatch):
    r = Rig(monkeypatch, vtype=2)
    r.v.fw_version = "4.7.3"
    r.v._request_version()
    assert [m.param_id for m in r.of("PARAM_REQUEST_READ")] == ["Q_ENABLE"]


@pytest.mark.parametrize("vtype,params,vtol", [(20, {}, True), (1, {"Q_ENABLE": 0}, False), (1, {"Q_ENABLE": 1}, True), (2, {"Q_ENABLE": 1}, True), (2, {}, False), (1, {}, False)])
def test_who_hovers_and_flies(monkeypatch, vtype, params, vtol):
    r = Rig(monkeypatch, vtype=vtype)
    for name, value in params.items():
        param(r, name, value)
    assert r.v.vtol is vtol


# ------------------------------------------------------------------ the server
GOTO, ALT = "/api/flight/goto", "/api/flight/altitude"
THERE = {"lat": HOME[0] + 0.001, "lon": HOME[1]}


@pytest.mark.parametrize("now,target,asks", [(5, 30, True), (14.9, 14.9, True), (30, 10, True), (15, 15, False), (30, 30, False)])
def test_low_forward_flight_of_a_quadplane_asks(client, connect, now, target, asks):  # noqa: F811
    v = connect(params=QUADPLANE, type_=1, armed=True, mode="LOITER", alt=now)
    r = post(client, GOTO, {**THERE, "alt": target})
    if asks:
        assert need_confirm(r) and "too low" in r.text and v.sent == []
        r = post(client, GOTO, {**THERE, "alt": target, "confirm": True})
    assert r.status_code == 200 and [m.command for m in v.got("COMMAND_INT")] == [REPOSITION]


@pytest.mark.parametrize("params,type_", [(PARAMS, 2), ({**PARAMS, "Q_ENABLE": 0.0}, 1)])
def test_others_are_not_asked(client, connect, params, type_):  # noqa: F811
    connect(params=params, type_=type_, armed=True, alt=5)
    assert post(client, GOTO, {**THERE, "alt": 5}).status_code == 200


def test_change_altitude_reaches_the_vehicle(client, connect):  # noqa: F811
    v = connect(params=QUADPLANE, type_=1, armed=True, alt=8)
    v.mode = GUIDED_P
    v.beat()
    assert post(client, ALT, {"alt": 25}).status_code == 200
    assert [(m.param1, m.param2) for m in v.commands(ALTITUDE)] == [(25, 3)] and not v.got("COMMAND_INT")
    assert client.get("/api/flight").json()["aim_alt"] == 25


@pytest.mark.parametrize("alt,code", [(0.5, 422), (0, 422), (-3, 422), (121, 409), (1e39, 422)])
def test_change_altitude_has_the_limits_of_a_target(client, connect, alt, code):  # noqa: F811
    v = connect(armed=True, alt=20)
    v.mode = GUIDED_C
    v.beat()
    r = post(client, ALT, {"alt": alt})
    assert r.status_code == code and v.sent == []
    if code == 409:
        assert need_confirm(r) and post(client, ALT, {"alt": alt, "confirm": True}).status_code == 200


def test_change_altitude_outside_guided_is_refused(client, connect):  # noqa: F811
    v = connect(armed=True, alt=20)
    r = post(client, ALT, {"alt": 25})
    assert r.status_code == 409 and "Guided" in r.text and v.sent == [] and FLIGHT.mode == "LOITER" and VEHICLE.armed
