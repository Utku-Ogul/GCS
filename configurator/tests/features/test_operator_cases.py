"""operators_replay.yaml, area "operators": one controller, and read-only observers through a separate door."""
import socket
import threading
import urllib.request

import pytest
from fastapi.testclient import TestClient

from app import safety
from app.flight import FLIGHT
from app.main import app
from app.observers import DOOR
from app.operators import OPERATORS
from app.settings import SETTINGS
from app.vehicle import VEHICLE, save_signing_keys
from fakes import fake_vehicle
from feature_utils import A, B, C, Clock, hdr

MODE = ("/api/flight/mode", {"mode": "RTL"})
CHANGES = {
    "vehicle": ("POST", *MODE),
    "mission": ("POST", "/api/flight/mission", {"items": [], "confirm": True}),
    "parameters": ("POST", "/api/vehicle/param", {"name": "WPNAV_SPEED", "value": 300.0, "confirm": True}),
    "connection": ("POST", "/api/vehicle/disconnect", {}),
    "settings": ("POST", "/api/settings", {"changes": {"source_lock": False}, "confirm": True}),
}


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(OPERATORS, "clock", c)
    monkeypatch.setattr(DOOR, "clock", c)
    return c


@pytest.fixture
def fv():
    with fake_vehicle() as v:
        yield v


def look(client, who, **kw):
    """What an open flight screen does all the time."""
    return client.get("/api/flight", headers=hdr(who, **kw))


def cmd(client, who):
    return client.post(MODE[0], json=MODE[1], headers=hdr(who))


def take(client, who, confirm=False):
    return client.post("/api/operator/take", json={"confirm": confirm}, headers=hdr(who))


def status(client, who, name=None):
    h = hdr(who, **({"X-GCS-Name": name} if name else {}))
    return client.get("/api/operator", headers=h).json()


def sent(fv):
    return len(fv.commands())


# ------------------------------------------------------------------ the control lease
def test_first_flight_screen_holds_control(client, clock, fv):
    assert look(client, A).status_code == 200
    r = look(client, B)
    assert r.status_code == 423 and "armed" not in r.text                # no flight data for the second one
    assert status(client, A)["you"] == "operator" and status(client, B)["you"] == "waiting"
    assert cmd(client, A).status_code == 200 and sent(fv) == 1


@pytest.mark.parametrize("what", CHANGES)
def test_nonholder_mutations_refused(client, clock, fv, what):
    look(client, A)
    method, path, body = CHANGES[what]
    r = client.request(method, path, json=body, headers=hdr(B))
    assert r.status_code == 423 and r.json()["detail"]
    assert client.request(method, path, json=body, headers=hdr()).status_code == 423      # also without a client id
    assert fv.sent == [] and VEHICLE.conn is not None and SETTINGS.get("source_lock") is True


def test_flight_screen_renews_control(client, clock):
    for _i in range(24):
        assert look(client, A).status_code == 200
        clock.t += 0.5
    assert take(client, B).status_code == 423 and status(client, A)["you"] == "operator"


def test_lease_boundary_at_ten_seconds(client, clock):
    look(client, A)
    clock.t += 9.999
    assert take(client, B).status_code == 423
    clock.t += 0.001
    assert take(client, B).status_code == 200 and status(client, B)["you"] == "operator"


def test_armed_expiry_requires_confirmation(client, clock):
    with fake_vehicle(armed=True) as fv:
        look(client, A)
        clock.t += 10.1
        assert look(client, B).status_code == 423                        # looking does not take over in flight
        r = take(client, B)
        assert r.status_code == 409 and r.json()["detail"]["need_confirm"]
        assert cmd(client, B).status_code == 423 and sent(fv) == 0
        assert take(client, B, True).status_code == 200
        assert cmd(client, B).status_code == 200 and sent(fv) == 1


def test_expired_lease_acquisition_race(clock, fv):
    for _i in range(20):
        OPERATORS.reset()
        OPERATORS.permit(A, armed=False)
        clock.t += 11
        gate, won = threading.Barrier(2), []

        def claim(who):
            gate.wait()
            try:
                OPERATORS.take(who, armed=False)
                won.append(who)
            except safety.SafetyError as e:
                assert e.code == 423
        ts = [threading.Thread(target=claim, args=(w,)) for w in (B, C)]
        [t.start() for t in ts]; [t.join() for t in ts]
        assert len(won) == 1 and OPERATORS.permit(won[0], armed=False) and not OPERATORS.permit({B: C, C: B}[won[0]], armed=False)


def test_stale_operator_cannot_resume(client, clock, fv):
    look(client, A)
    clock.t += 10.1
    assert take(client, B).status_code == 200
    clock.t += 0.9
    assert look(client, A).status_code == 423 and cmd(client, A).status_code == 423
    assert sent(fv) == 0 and status(client, B)["you"] == "operator"


def test_same_operator_resumes_if_nobody_took_over(client, clock):
    with fake_vehicle(armed=True) as fv:
        look(client, A)
        clock.t += 60                                                    # suspended laptop
        assert look(client, A).status_code == 200 and cmd(client, A).status_code == 200 and sent(fv) == 1


def test_operator_release_makes_control_available(client, clock, fv):
    look(client, A)
    assert client.post("/api/operator/release", headers=hdr(A), json={}).status_code == 200
    look(client, A)                                                      # the screen of A stays open and polls
    assert status(client, A)["you"] != "operator"
    assert take(client, B).status_code == 200 and look(client, A).status_code == 423


def test_handover_to_named_waiter(client, clock, fv):
    look(client, A)
    status(client, C, "Carol"); status(client, B, "Bob <b>")
    waiting = {w["name"]: w["id"] for w in status(client, A)["waiting"]}
    assert set(waiting) == {"Carol", "Bob <b>"} and B not in str(status(client, A))      # ids are secret
    r = client.post("/api/operator/give", json={"to": waiting["Bob <b>"]}, headers=hdr(A))
    assert r.status_code == 200
    assert [cmd(client, w).status_code for w in (A, B, C)] == [423, 200, 423] and sent(fv) == 1
    assert client.post("/api/operator/give", json={"to": "nobody"}, headers=hdr(B)).status_code == 404


def test_unlocked_local_browsers_can_command(client, clock, fv):
    look(client, A)
    r = client.post("/api/settings", json={"changes": {"operator_lock": False}, "confirm": True}, headers=hdr(A))
    assert r.status_code == 200
    assert cmd(client, A).status_code == 200 and cmd(client, B).status_code == 200 and sent(fv) == 2


def test_waiting_browser_does_not_keep_heartbeat_alive(client, clock, fv):
    look(client, A)
    safety.PRESENCE._last = None
    look(client, B)
    assert safety.PRESENCE.age() is None
    look(client, A)
    assert safety.PRESENCE.active()


# ------------------------------------------------------------------ the observer door
def viewer(ip="192.0.2.10"):
    return TestClient(DOOR.app, base_url="http://192.0.2.1:8090", client=(ip, 50000))


def join(code, ip="192.0.2.10", name="Eve"):
    v = viewer(ip)
    r = v.get("/api/observe/join", headers={"X-GCS-Observer-Code": code, "X-GCS-Name": name})
    if r.status_code == 200:
        v.headers["X-GCS-Observer"] = r.json()["session"]
    return v, r


@pytest.fixture
def door(clock):
    """The door without a network server."""
    SETTINGS.force(observers=True)
    DOOR.open(serve=False)
    yield DOOR
    DOOR.close()


def test_observers_off_refuses_remote_viewer(clock, fv):
    assert SETTINGS.get("observers") is False and DOOR.port_open is None
    v, r = join("ANYCODE1")
    assert r.status_code == 403
    assert v.get("/api/flight").status_code in (401, 403)
    remote = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.0.2.10", 5))     # the operator's port
    assert remote.get("/api/flight", headers=hdr(B)).status_code == 403


def test_observer_door_opens_on_distinct_port(client, clock, fv, monkeypatch):
    monkeypatch.setattr(DOOR, "port", 0)
    look(client, A)
    r = client.post("/api/settings", json={"changes": {"observers": True}, "confirm": True}, headers=hdr(A))
    assert r.status_code == 200
    try:
        info = client.get("/api/observers", headers=hdr(A)).json()
        assert info["port"] == DOOR.port_open and info["port"] not in (0, 8080)
        base = f"http://127.0.0.1:{info['port']}"

        def get(path, **h):
            return urllib.request.urlopen(urllib.request.Request(base + path, headers=h), timeout=5).read().decode()
        assert 'data-observer="1"' in get("/")
        import json
        ses = json.loads(get("/api/observe/join", **{"X-GCS-Observer-Code": info["code"]}))["session"]
        FLIGHT.last_mission = {"items": [{"seq": 1, "command": 16, "x": 40.0, "y": 30.0}], "home": None}
        FLIGHT.messages.append({"t": 1, "sev": "info", "text": "hello observer"})
        FLIGHT.t["lat"] = 41.5
        st = json.loads(get("/api/flight", **{"X-GCS-Observer": ses}))
        assert st["telemetry"]["lat"] == 41.5 and st["mode"] == "LOITER" and "hello observer" in str(st["messages"])
        assert json.loads(get("/api/flight/mission", **{"X-GCS-Observer": ses}))["items"][0]["x"] == 40.0
        assert fv.sent == []                                             # watching sends nothing to the vehicle
    finally:
        DOOR.close()
        FLIGHT.last_mission = None
        FLIGHT.messages.clear()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", info["port"]), 1)


def test_busy_port_leaves_observers_off(client, clock, fv, monkeypatch):
    s = socket.socket(); s.bind(("0.0.0.0", 0)); s.listen()
    monkeypatch.setattr(DOOR, "port", s.getsockname()[1])
    r = client.post("/api/settings", json={"changes": {"observers": True}, "confirm": True}, headers=hdr(A))
    s.close()
    assert r.status_code == 409 and SETTINGS.get("observers") is False and DOOR.port_open is None


def test_observer_access_code_rotates(door, fv):
    old = door.code
    door.close(); door.open(serve=False)
    assert door.code != old and len(door.code) >= 8
    assert join(old)[1].status_code == 403 and join(door.code)[1].status_code == 200


def test_observer_default_capacity(door, fv):
    v1, v2 = join(door.code, "192.0.2.11")[0], join(door.code, "192.0.2.12")[0]
    assert join(door.code, "192.0.2.13")[1].status_code == 429
    assert v1.get("/api/flight").status_code == v2.get("/api/flight").status_code == 200


def test_observer_capacity_range(client, door, fv, clock):
    for n, bad in ((1, 0), (10, 11)):
        for value, want in ((bad, 422), (n, 200)):
            r = client.post("/api/settings", json={"changes": {"max_observers": value}, "confirm": True}, headers=hdr(A))
            assert r.status_code == want
        for s in door.sessions():
            door.remove(s["id"])
        got = [join(door.code, f"192.0.2.{20 + i}")[1].status_code for i in range(n + 1)]
        assert got == [200] * n + [429]


@pytest.mark.parametrize("what", CHANGES)
def test_observer_writes_refused_with_operator_id(client, door, fv, what):
    look(client, A)
    v, _r = join(door.code)
    method, path, body = CHANGES[what]
    for who in (C, A):
        assert v.request(method, path, json=body, headers=hdr(who)).status_code == 403
    assert v.put("/api/builds/x", json={}).status_code == 403 and v.delete("/api/flight/mission").status_code == 403
    assert fv.sent == [] and SETTINGS.get("source_lock") is True


def test_observer_does_not_sustain_heartbeat(door, fv):
    v, w = join(door.code, "192.0.2.11")[0], join(door.code, "192.0.2.12")[0]
    safety.PRESENCE._last = None
    for x in (v, w):
        assert x.get("/api/flight", headers=hdr(A)).status_code == 200
        x.get("/api/vehicle", headers=hdr(A))
    assert safety.PRESENCE.age() is None


def test_observer_waiting_does_not_gain_control(client, door, fv, clock):
    look(client, A)
    v, _r = join(door.code)
    for _i in range(6):
        clock.t += 2
        assert v.get("/api/flight", headers=hdr(C)).status_code == 200
    assert v.post(MODE[0], json=MODE[1], headers=hdr(C)).status_code == 403 and fv.sent == []
    assert OPERATORS.status(C, False)["you"] != "operator"


def test_operator_removes_selected_observer(client, door, fv):
    look(client, A)
    v, w = join(door.code, name="First")[0], join(door.code, name="Second")[0]
    code = door.code
    ids = {s["name"]: s["id"] for s in client.get("/api/observers", headers=hdr(A)).json()["sessions"]}
    assert client.post("/api/observers/remove", json={"id": ids["First"]}, headers=hdr(A)).status_code == 200
    assert v.get("/api/flight").status_code == 401 and w.get("/api/flight").status_code == 200
    assert [s["name"] for s in door.sessions()] == ["Second"]
    assert door.code != code and join(code)[1].status_code == 403        # cannot simply come back with the old code


def test_observer_switch_off_disconnects_all(client, door, fv):
    look(client, A)
    v, code = join(door.code)[0], door.code
    r = client.post("/api/settings", json={"changes": {"observers": False}}, headers=hdr(A))
    assert r.status_code == 200
    assert v.get("/api/flight").status_code in (401, 403) and join(code)[1].status_code == 403


def test_observers_can_be_switched_off_in_flight(client, door, clock):
    with fake_vehicle(armed=True):
        look(client, A)
        r = client.post("/api/settings", json={"changes": {"observers": False}}, headers=hdr(A))
        assert r.status_code == 200 and SETTINGS.get("observers") is False


def test_observer_view_hides_sensitive_configuration(client, door, fv):
    save_signing_keys({"1": "ab" * 32})
    look(client, A)
    v, r = join(door.code)
    texts = [r.text] + [v.get(p).text for p in ("/api/flight", "/api/vehicle", "/api/flight/status", "/api/flight/mission")]
    for secret in ("ab" * 32, door.code, A, "source_lock"):
        assert not any(secret in t for t in texts), secret
    for p in ("/api/settings", "/api/observers", "/api/vehicle/signing", "/api/vehicle/params", "/api/logs/files", "/api/builds",
              "/api/operator", "/api/replay/files", "/openapi.json", "/docs"):
        assert v.get(p).status_code in (403, 404), p


def test_observer_wrong_codes_throttle_address(door, fv, clock):
    for _i in range(10):
        assert join("WRONG999", "192.0.2.50")[1].status_code == 403
        clock.t += 1
    assert join(door.code, "192.0.2.50")[1].status_code == 429
    assert join(door.code, "192.0.2.51")[1].status_code == 200
    clock.t += 58
    assert join(door.code, "192.0.2.50")[1].status_code == 429
    clock.t += 2
    assert join(door.code, "192.0.2.50")[1].status_code == 200


def test_idle_observer_frees_the_slot(door, fv, clock):
    SETTINGS.force(max_observers=1)
    v, _r = join(door.code)
    clock.t += 11
    assert join(door.code, "192.0.2.60")[1].status_code == 200
    assert v.get("/api/flight").status_code == 401
