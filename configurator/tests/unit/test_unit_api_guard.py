"""Protection that applies to every endpoint. The endpoints come from the application itself (app.routes): one that is added later
without the protection, or without an entry in BODIES, makes these tests fail."""
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from test_unit_api_support import A, B, H, REPLAY, VEHICLE, browser, clean, client, clock, connect, seen  # noqa: F401

from app import i18n, main, safety
from app.main import app
from app.observers import DOOR
from app.operators import LEASE_S, OPERATORS
from app.safety import PRESENCE
from app.settings import SETTINGS

GEO = {"items": [], "confirm": True}
# A valid request for every endpoint that is not a GET: without the protection it would really do something
BODIES = {
    ("POST", "/api/generate"): {},
    ("POST", "/api/export"): {},
    ("PUT", "/api/builds/{name:path}"): {},
    ("DELETE", "/api/builds/{name:path}"): None,
    ("POST", "/api/vehicle/connect"): {"url": "udpin:127.0.0.1:14551"},
    ("POST", "/api/simulator/start"): {},
    ("POST", "/api/simulator/stop"): {},
    ("POST", "/api/vehicle/disconnect"): {},
    ("POST", "/api/vehicle/refresh"): {},
    ("POST", "/api/vehicle/write"): {"params": [{"name": "WPNAV_SPEED", "value": 600}]},
    ("POST", "/api/vehicle/reboot"): {},
    ("POST", "/api/flight/command"): {"command": 241, "params": [1]},
    ("POST", "/api/vehicle/param"): {"name": "WPNAV_SPEED", "value": 600, "confirm": True},
    ("POST", "/api/flight/mission/current"): {"seq": 1},
    ("POST", "/api/flight/mode"): {"mode": "RTL"},
    ("POST", "/api/flight/arm"): {"arm": True},
    ("POST", "/api/flight/emergency-stop"): {"confirm": "STOP MOTORS"},
    ("POST", "/api/flight/takeoff"): {"alt": 10},
    ("POST", "/api/flight/goto"): {"lat": 40.001, "lon": 30.0, "alt": 20},
    ("POST", "/api/flight/altitude"): {"alt": 20},
    ("POST", "/api/flight/speed"): {"speed": 5},
    ("POST", "/api/flight/mission/start"): {},
    ("POST", "/api/flight/mission"): {"items": [{"command": 16, "lat": 40.001, "lon": 30.0, "alt": 20}], "confirm": True},
    ("DELETE", "/api/flight/mission"): None,
    ("POST", "/api/flight/fence"): GEO,
    ("POST", "/api/flight/rally"): GEO,
    ("POST", "/api/vehicle/logs/download"): {"id": 1},
    ("POST", "/api/vehicle/logs/cancel"): {},
    ("POST", "/api/vehicle/logs/erase"): {"confirm": True},
    ("POST", "/api/vehicle/signing"): {"enable": True, "confirm": True},
    ("POST", "/api/vehicle/signing/export"): {"confirm": True},
    ("POST", "/api/vehicle/signing/forget"): {"system": 1, "confirm": True},
    ("POST", "/api/settings"): {"changes": {"source_lock": False}, "confirm": True},
    ("POST", "/api/operator/take"): {"confirm": True},
    ("POST", "/api/operator/release"): {},
    ("POST", "/api/operator/give"): {"to": "0123456789"},
    ("POST", "/api/observers/remove"): {"id": "0123456789"},
    ("POST", "/api/replay/open"): {"name": "a.tlog"},
    ("POST", "/api/replay/control"): {"action": "stop"},
    ("DELETE", "/api/replay/files/{name}"): None,
}
# Readable while somebody else is in control: nothing about the vehicle in them
PUBLIC = {"/api/version", "/api/catalog", "/api/param-names/{version}", "/api/operator"}
OPERATOR_ACTIONS = {"/api/operator/take", "/api/operator/release", "/api/operator/give"}         # they check the holder themselves
# These GET requests make us transmit on the link
TRANSMITTING_GETS = {"/api/flight/mission", "/api/flight/fence", "/api/flight/rally", "/api/vehicle/logs"}
# Allowed during playback; everything else that changes something is refused
WHILE_REPLAYING = {"/api/generate", "/api/export", "/api/builds/{name:path}", "/api/vehicle/connect", "/api/vehicle/disconnect", "/api/simulator/start",
                   "/api/simulator/stop", "/api/settings", "/api/observers/remove", "/api/replay/open", "/api/replay/control",
                   "/api/replay/files/{name}", *OPERATOR_ACTIONS}

ROUTES = sorted((m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods if r.path != "/")
CHANGING = [r for r in ROUTES if r[0] != "GET"]
READING = [r for r in ROUTES if r[0] == "GET"]
ids = lambda r: f"{r[0]} {r[1]}"        # noqa: E731


def call(c, route, headers):
    method, path = route
    url = re.sub(r"\{\w+\}", {"/api/param-names/{version}": "4.6"}.get(path, "x"), path)
    body = BODIES.get(route)
    return c.request(method, url, headers=headers, **({} if body is None else {"json": body}))


@pytest.fixture
def replaying(monkeypatch):
    monkeypatch.setattr(REPLAY, "active", True)
    monkeypatch.setattr(REPLAY, "status", lambda: {"active": True})
    yield
    monkeypatch.undo()


@pytest.fixture
def watched(monkeypatch):
    """Records which endpoint functions were entered."""
    entered = []
    for r in app.routes:
        if isinstance(r, APIRoute):
            def spy(*a, _call=r.dependant.call, _path=r.path, **kw):
                entered.append(_path)
                return _call(*a, **kw)
            monkeypatch.setattr(r.dependant, "call", spy)
    return entered


# ------------------------------------------------------------------ the list of endpoints
def test_every_changing_endpoint_has_a_test_request():
    assert set(CHANGING) == set(BODIES)


def test_nothing_outside_api_changes_anything():
    outside = [r for r in app.routes if not r.path.startswith("/api/")]
    assert outside and all((getattr(r, "methods", None) or {"GET"}) <= {"GET", "HEAD"} for r in outside)


@pytest.mark.parametrize("path", ["/", "/index.html", "/fly.html", "/api/nothing", "/api/flight"])
@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_other_methods_do_not_work(client, connect, method, path):
    v = connect()
    assert client.request(method, path, headers=seen(client=A)).status_code in (404, 405) and v.sent == []


# ------------------------------------------------------------------ cross-site requests, foreign hosts, the network
FOREIGN = [{"X-GCS-Request": None}, {"X-GCS-Request": "0"}, {"X-GCS-Request": "true"}, {"Origin": "http://evil.example"}, {"Origin": "null"},
           {"Origin": "http://127.0.0.1.evil.example:8080"}]


@pytest.mark.parametrize("route", CHANGING, ids=ids)
def test_cross_site_request_refused(client, connect, watched, route):
    v = connect()
    for bad in FOREIGN:
        r = call(client, route, {k: x for k, x in {**seen(), **bad}.items() if x is not None})
        assert r.status_code == 403 and isinstance(r.json()["detail"], str), bad
        assert v.sent == [] and watched == [] and OPERATORS.holder is None, bad


@pytest.mark.parametrize("route", ROUTES, ids=ids)
def test_foreign_host_name_refused(client, connect, watched, route):
    v = connect()
    assert call(client, route, seen(Host="attacker.example:8080")).status_code == 421
    assert v.sent == [] and watched == []


@pytest.mark.parametrize("route", ROUTES, ids=ids)
def test_other_computers_refused(monkeypatch, connect, watched, route):
    v = connect()
    lan = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.168.1.50", 5555))
    monkeypatch.delenv("GCS_TOKEN", raising=False)
    for headers in ({}, {"X-GCS-Token": ""}, {"X-Forwarded-For": "127.0.0.1"}):
        assert call(lan, route, seen(**headers)).status_code == 403, headers
    monkeypatch.setenv("GCS_TOKEN", "s3cret")
    for headers in ({}, {"X-GCS-Token": "wrong"}, {"Authorization": "Bearer wrong"}, {"Authorization": "s3cret"}):
        r = call(lan, route, seen(**headers))
        assert r.status_code == 401 and "s3cret" not in r.text, headers
    assert v.sent == [] and watched == []


def test_a_browser_asks_for_the_token(monkeypatch, connect):
    """It cannot send a header of its own when it opens the page: it asks for a name and a password."""
    lan = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.168.1.50", 5555))
    monkeypatch.setenv("GCS_TOKEN", "s3cret:\u015fifre")
    r = lan.get("/")
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic ")
    assert lan.get("/", auth=("anyone".encode(), "s3cret:\u015fifre".encode())).status_code == 200
    assert lan.get("/", auth=(b"s3cret", b"wrong")).status_code == 401


@pytest.mark.parametrize("headers", [{"X-GCS-Token": "s3cret"}, {"Authorization": "Bearer s3cret"}])
def test_token_admits_another_computer(monkeypatch, connect, headers):
    monkeypatch.setenv("GCS_TOKEN", "s3cret")
    v = connect()
    lan = TestClient(app, base_url="http://127.0.0.1:8080", client=("192.168.1.50", 5555))
    assert lan.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(**headers)).status_code == 200
    assert len(v.commands(176)) == 1


@pytest.mark.parametrize("host", ["127.0.0.1:8080", "127.0.0.1", "localhost:9999", "LOCALHOST", "[::1]:8080"])
def test_own_names_accepted(client, host):
    assert client.get("/api/version", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["", "127.0.0.1.nip.io", "localhost.evil.example", "192.168.1.5:8080", "evil@localhost.x"])
def test_other_names_refused(client, host):
    assert client.get("/", headers={"Host": host}).status_code == 421


def test_extra_host_from_environment(client, monkeypatch):
    monkeypatch.setenv("GCS_ALLOWED_HOSTS", " Field-PC , other")
    assert client.get("/api/version", headers={"Host": "field-pc:8080"}).status_code == 200
    assert client.get("/api/version", headers={"Host": "third:8080"}).status_code == 421


# ------------------------------------------------------------------ one browser in control
@pytest.mark.parametrize("route", [r for r in CHANGING if r[1] not in OPERATOR_ACTIONS], ids=ids)
def test_only_the_operator_can_change_anything(client, connect, watched, route):
    v = connect()
    assert client.get("/api/flight", headers=seen(client=A)).status_code == 200
    watched.clear()
    for v.armed in (False, True):
        v.beat()
        for who in (B, None, "short", "x" * 65, "browser b 0123456789"):
            r = call(client, route, seen(client=who))
            assert r.status_code == 423 and isinstance(r.json()["detail"], str), (who, v.armed)
            assert v.sent == [] and watched == [] and OPERATORS.holder == A, (who, v.armed)


@pytest.mark.parametrize("path", sorted(OPERATOR_ACTIONS))
def test_operator_actions_check_the_holder(client, connect, path):
    v = connect()
    client.get("/api/flight", headers=seen(client=A))
    assert call(client, ("POST", path), seen(client=B)).status_code == 423
    assert OPERATORS.holder == A and v.sent == []


@pytest.mark.parametrize("route", READING, ids=ids)
def test_only_the_operator_reads_vehicle_data(client, connect, watched, route):
    v = connect()
    client.get("/api/flight", headers=seen(client=A))
    watched.clear()
    r = call(client, route, seen(client=B))
    if route[1] in PUBLIC:
        assert r.status_code == 200 and watched == [route[1]]
    else:
        assert r.status_code == 423 and watched == []
    assert v.sent == []


@pytest.mark.parametrize("route", CHANGING, ids=ids)
def test_the_operator_is_let_through(client, watched, route, monkeypatch):
    """Counter-check of the refusals above: the same request reaches the endpoint when the operator sends it."""
    monkeypatch.setattr(VEHICLE, "connect", lambda *a, **k: (_ for _ in ()).throw(main.VehicleError("no link in this test")))
    monkeypatch.setattr(main.SIM, "start", lambda *a: None)
    client.get("/api/flight", headers=seen(client=A))
    watched.clear()
    r = call(client, route, seen(client=A))
    assert r.status_code not in (423, 421, 403, 401, 500) and watched == [route[1]]


def test_lock_switched_off_lets_everybody_in(client, connect):
    v = connect()
    SETTINGS.force(operator_lock=False)
    client.get("/api/flight", headers=seen(client=A))
    assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(client=B)).status_code == 200
    assert len(v.commands(176)) == 1


def test_a_command_renews_the_lease(client, connect, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(OPERATORS, "clock", lambda: now[0])
    connect()
    for _i in range(3):
        assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(client=A)).status_code == 200
        now[0] += LEASE_S - 0.1
        assert client.post("/api/flight/mode", json={"mode": "LAND"}, headers=seen(client=B)).status_code == 423


def test_reading_static_data_takes_no_control(client):
    for path in ("/api/version", "/api/catalog", "/api/param-names/4.6", "/api/operator", "/api/settings", "/api/builds"):
        assert client.get(path, headers=seen(client=B)).status_code == 200
    assert OPERATORS.holder is None


def test_armed_takeover_is_never_silent(client, connect, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(OPERATORS, "clock", lambda: now[0])
    v = connect(armed=True)
    client.get("/api/flight", headers=seen(client=A))
    now[0] += 60
    assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(client=B)).status_code == 423
    assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen()).status_code == 423
    assert v.sent == [] and OPERATORS.holder == A
    r = client.post("/api/operator/take", json={}, headers=seen(client=B))
    assert r.status_code == 409 and r.json()["detail"]["need_confirm"]
    assert client.post("/api/operator/take", json={"confirm": True}, headers=seen(client=B)).json()["you"] == "operator"
    assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(client=B)).status_code == 200


# ------------------------------------------------------------------ is somebody watching?  (decides about the GCS heartbeat)
@pytest.fixture
def nobody(monkeypatch):
    monkeypatch.setattr(PRESENCE, "_last", None)


@pytest.mark.parametrize("path,headers,counts", [
    ("/api/flight", H, True), ("/api/vehicle", H, True), ("/api/flight?observer=0", H, True),
    ("/api/flight?observer=1", H, False), ("/api/vehicle?observer=1", H, False),
    ("/api/flight", {}, False), ("/api/vehicle", {"X-GCS-Request": "0"}, False),        # an <img> on another page
    ("/api/flight/status", H, False), ("/api/flight/commands", H, False), ("/api/operator", H, False), ("/api/version", H, False),
    ("/api/settings", H, False), ("/", H, False), ("/fly.html", H, False)])
def test_which_requests_count_as_watching(client, nobody, path, headers, counts):
    assert client.get(path, headers=headers).status_code == 200
    assert PRESENCE.active() is counts


@pytest.mark.parametrize("path,body", [("/api/flight/mode", {"mode": "RTL"}), ("/api/operator/take", {"confirm": True})])
def test_commands_do_not_count_as_watching(client, connect, nobody, path, body):
    connect()
    client.post(path, json=body, headers=seen(client=A))
    assert not PRESENCE.active()


def test_open_configurator_tab_does_not_replace_the_flight_screen(client, connect, nobody, monkeypatch):
    connect(mode="LOITER", armed=True)
    monkeypatch.setattr(PRESENCE, "_flown", False)
    client.get("/api/vehicle", headers=H)
    assert PRESENCE.active(), "nobody has used the flight screen for this vehicle"
    client.get("/api/flight", headers=H)
    monkeypatch.setattr(PRESENCE, "_last", None)                   # the flight screen was closed
    client.get("/api/vehicle", headers=H)
    assert not PRESENCE.active()
    main._forget_vehicle()
    client.get("/api/vehicle", headers=H)
    assert PRESENCE.active()


def test_refused_browser_does_not_keep_the_heartbeat_alive(client, connect, monkeypatch):
    connect()
    client.get("/api/flight", headers=seen(client=A))
    monkeypatch.setattr(PRESENCE, "_last", None)
    assert client.get("/api/flight", headers=seen(client=B)).status_code == 423
    assert client.get("/api/vehicle", headers=seen(client=B)).status_code == 423
    assert not PRESENCE.active()


# ------------------------------------------------------------------ playback: nothing may reach a vehicle
@pytest.mark.parametrize("route", CHANGING, ids=ids)
def test_playback_refuses_everything_that_could_transmit(client, connect, watched, replaying, route, monkeypatch):
    monkeypatch.setattr(VEHICLE, "connect", lambda *a, **k: (_ for _ in ()).throw(main.VehicleError("no link in this test")))
    monkeypatch.setattr(main.SIM, "start", lambda *a: None)
    v = connect()
    r = call(client, route, seen(client=A))
    if route[1] in WHILE_REPLAYING:
        assert watched == [route[1]]
    else:
        assert r.status_code == 409 and watched == [] and "recording" in r.json()["detail"]
    assert v.sent == []


@pytest.mark.parametrize("route", READING, ids=ids)
def test_playback_refuses_downloads(client, connect, watched, replaying, route):
    v = connect()
    r = call(client, route, seen(client=A))
    if route[1].startswith(tuple(TRANSMITTING_GETS)):
        assert r.status_code == 409 and watched == []
    else:
        assert watched == [route[1]]
    assert v.sent == []


@pytest.mark.parametrize("route", READING, ids=ids)
def test_which_get_requests_transmit(client, connect, route):
    """A new GET that sends something must be added to REPLAY_NO_GET in the application."""
    v = connect()
    call(client, route, seen(client=A))
    assert bool(v.sent) is (route[1] in TRANSMITTING_GETS)
    if v.sent:
        assert route[1].startswith(main.REPLAY_NO_GET)


def test_control_is_checked_before_playback(client, connect, replaying):
    connect()
    client.get("/api/flight", headers=seen(client=A))
    assert client.post("/api/flight/mode", json={"mode": "RTL"}, headers=seen(client=B)).status_code == 423


# ------------------------------------------------------------------ the read-only door for observers
WATCHABLE = {"/api/flight", "/api/flight/status", "/api/flight/mission", "/api/vehicle", "/api/version"}


@pytest.fixture
def observer(connect):
    v = connect()
    DOOR.open(serve=False)
    c = TestClient(DOOR.app, base_url="http://192.168.1.10:8090", client=("192.168.1.50", 5555))
    token = c.get("/api/observe/join", headers={"X-GCS-Observer-Code": DOOR.code}).json()["session"]
    return v, c, {**seen(client=A), "X-GCS-Observer": token}


@pytest.mark.parametrize("route", ROUTES, ids=ids)
def test_observers_can_only_watch(observer, watched, route, monkeypatch):
    v, c, headers = observer
    monkeypatch.setattr(PRESENCE, "_last", None)
    main.FLIGHT._streams_for = None                  # even when the telemetry has stopped an observer asks for nothing
    r = call(c, route, headers)
    if route[0] == "GET" and route[1] in WATCHABLE:
        assert r.status_code == 200
    else:
        assert r.status_code == 403 and r.json() == {"detail": "Observers can only watch"}
    assert v.sent == [] and watched == [] and OPERATORS.holder is None and not PRESENCE.active()


@pytest.mark.parametrize("path", sorted(WATCHABLE - {"/api/version"}))
@pytest.mark.parametrize("token", [None, "", "wrong"])
def test_observer_without_admission(observer, path, token):
    _v, c, headers = observer
    headers = {k: x for k, x in {**headers, "X-GCS-Observer": token}.items() if x is not None}
    assert c.get(path, headers=headers).status_code == 401


def test_observer_sees_the_flight_but_no_secrets(observer):
    v, c, headers = observer
    v.armed = True; v.beat(); v.position(40.001, 30.002, 25)
    VEHICLE.params["MAV_GCS_SYSID"] = 254.0
    st = c.get("/api/flight", headers=headers).json()
    assert st["armed"] is True and st["mode"] == "LOITER" and st["telemetry"]["alt"] == 25 and st["telemetry"]["lat"] == 40.001
    assert (st["signing"], st["gcs_failsafe"], st["link"], st["recording"], st["other_gcs"]) == (None, None, None, None, [])
    assert "observers" not in st and "fake:" not in str(st)
    assert c.get("/api/vehicle", headers=headers).json() == {"connected": True, "armed": True, "firmware": "4.6.3"}


def test_observer_mission_is_the_last_known_one(observer):
    v, c, headers = observer
    assert c.get("/api/flight/mission", headers=headers).json() == {"items": [], "home": None}
    main.FLIGHT.last_mission = {"items": [{"seq": 1}], "home": {"lat": 1}}
    assert c.get("/api/flight/mission", headers=headers).json() == {"items": [{"seq": 1}], "home": {"lat": 1}}
    assert v.sent == []


def test_observer_during_playback(observer, monkeypatch):
    v, c, headers = observer
    monkeypatch.setattr(REPLAY, "active", True)
    monkeypatch.setattr(REPLAY, "status", lambda: {"active": True, "position": 3})
    v.clock.now += 100
    st = c.get("/api/flight", headers=headers).json()
    assert st["connected"] is True and st["link_age_s"] == 0 and st["replay"]["position"] == 3
    monkeypatch.setattr(REPLAY, "active", False)
    st = c.get("/api/flight", headers=headers).json()
    assert st["connected"] is False and st["link_age_s"] >= 100


# ------------------------------------------------------------------ size of a request
LIMIT = 2 * 1024 * 1024


@pytest.mark.parametrize("size,code", [(LIMIT + 1, 413), (LIMIT, 422), (10, 422)])
def test_body_size_limit(client, connect, size, code):
    v = connect()
    r = client.post("/api/flight/arm", content=b" " * size, headers={**seen(), "Content-Type": "application/json"})
    assert r.status_code == code and v.sent == [] and safety.MAX_BODY_BYTES == LIMIT


@pytest.mark.parametrize("method,path", [("PUT", "/api/builds/x"), ("POST", "/api/vehicle/write"), ("PATCH", "/api/flight")])
def test_body_size_limit_on_all_methods(client, method, path):
    r = client.request(method, path, content=b" " * (LIMIT + 1), headers=seen())
    assert r.status_code == 413 and "2048 KiB" in r.json()["detail"]


@pytest.mark.parametrize("length", ["-1", "-99999999", "abc", "", "1e3", "0x10"])
def test_nonsense_content_length(client, connect, length):
    v = connect()
    r = client.post("/api/flight/arm", content=b'{"arm": true}', headers={**seen(), "Content-Length": length})
    assert r.status_code == 413 and v.sent == []


def test_chunked_body_refused(client, connect):
    v = connect()
    r = client.post("/api/flight/arm", content=iter([b'{"arm":', b" true}"]), headers=seen())
    assert r.status_code == 411 and "chunked" in r.json()["detail"] and v.sent == []


def test_refused_requests_do_not_take_control(client):
    client.post("/api/flight/arm", content=b" " * (LIMIT + 1), headers=seen(client=A))
    assert OPERATORS.holder is None


# ------------------------------------------------------------------ headers of the answers
@pytest.mark.parametrize("path,code", [("/", 200), ("/fly.html", 200), ("/fly.js", 200), ("/api/version", 200), ("/api/vehicle/jobs/x", 404),
                                       ("/missing.js", 404)])
def test_security_headers_everywhere(client, path, code):
    r = client.get(path, headers=H)
    assert r.status_code == code
    csp = dict(x.strip().split(" ", 1) for x in r.headers["content-security-policy"].split(";"))
    assert csp["default-src"] == "'self'" and csp["object-src"] == csp["frame-ancestors"] == csp["base-uri"] == "'none'"
    assert "'unsafe-inline'" not in csp["script-src"] and "'unsafe-eval'" not in csp["script-src"]
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("path,value", [("/", "no-cache"), ("/fly.html", "no-cache"), ("/fly.js", "no-cache"), ("/api/version", None)])
def test_old_interface_files_are_never_reused(client, path, value):
    assert client.get(path).headers.get("cache-control") == value


def test_pages_exist(client):
    assert client.get("/").headers["content-type"].startswith("text/html") and client.get("/").text == client.get("/index.html").text


@pytest.mark.parametrize("path", ["/../app/main.py", "/%2e%2e/app/main.py", "/..%2fapp%2fmain.py", "/%2e%2e%2f%2e%2e%2fVERSION"])
def test_static_files_stay_in_their_folder(client, path):
    r = client.get(path)
    assert r.status_code == 404 and "FastAPI" not in r.text


# ------------------------------------------------------------------ language of the messages
@pytest.mark.parametrize("header,turkish", [("tr", True), ("TR", True), ("tr-TR", True), (" tr ", True), ("en", False), (None, False), ("de", False),
                                            ("", False), ("x" * 5000, False)])
def test_language_of_messages(client, header, turkish):
    text = "Vehicle not connected"
    r = client.post("/api/flight/arm", json={"arm": False}, headers={**H, **({"X-GCS-Lang": header} if header is not None else {})})
    assert r.status_code == 409
    assert r.json()["detail"] == (i18n._CATALOGS["tr"][text] if turkish else text)
    assert i18n._CATALOGS["tr"][text] != text


def test_language_also_applies_to_refusals_of_the_guard(client):
    r = client.post("/api/flight/arm", json={}, headers={"X-GCS-Lang": "tr"})
    assert r.status_code == 403 and r.json()["detail"] == i18n._CATALOGS["tr"]["Missing X-GCS-Request header (CSRF protection)"]


def test_language_does_not_leak_into_the_next_request(client):
    client.post("/api/flight/arm", json={"arm": False}, headers={**H, "X-GCS-Lang": "tr"})
    assert client.post("/api/flight/arm", json={"arm": False}, headers=H).json()["detail"] == "Vehicle not connected"


# ------------------------------------------------------------------ no vehicle, and a vehicle that has fallen silent
NEEDS_VEHICLE = [r for r in CHANGING if r[1].startswith(("/api/flight/", "/api/vehicle/"))
                 and r[1] not in ("/api/vehicle/connect", "/api/vehicle/disconnect", "/api/vehicle/logs/cancel", "/api/vehicle/signing/forget")]
NEEDS_VEHICLE += [("GET", p) for p in sorted(TRANSMITTING_GETS)]


@pytest.mark.parametrize("route", NEEDS_VEHICLE, ids=ids)
def test_without_a_vehicle(client, clock, route):
    main.FLIGHT.mode = "GUIDED"              # still shown after the connection was closed
    r = call(client, route, seen("GUIDED", client=A))
    assert r.status_code in (400, 404, 409) and r.json()["detail"]


@pytest.mark.parametrize("route", NEEDS_VEHICLE, ids=ids)
def test_vehicle_silent_for_six_seconds(client, connect, route):
    v = connect(mode="GUIDED")
    v.clock.now += 6
    r = call(client, route, seen(client=A))
    tried = {"/api/flight/emergency-stop": {400}, "/api/flight/mode": {176}}.get(route[1], set())      # RTL and stop: the way there may still work
    if route[1] == "/api/vehicle/signing/export":        # reads a local file, no link needed
        assert r.status_code == 404
    elif not tried:
        assert r.status_code in (400, 409) and r.json()["detail"]
    else:
        assert r.status_code == 200                      # and here it does: the vehicle confirms
    assert {m.command for m in v.sent} == tried


# ------------------------------------------------------------------ errors tell nothing about the computer
@pytest.mark.parametrize("route", ROUTES, ids=ids)
def test_errors_do_not_show_internals(client, connect, route):
    connect()
    for body in (None, "[]", "{}", "{broken", '{"params": 1}', '"' + "A" * 300 + '"'):
        r = client.request(route[0], re.sub(r"\{\w+\}", "no%20such", route[1]), content=body, headers={**seen(client=A), "Content-Type": "application/json"})
        assert r.status_code != 500
        if r.status_code >= 400:
            assert not re.search(r"Traceback|File \"|site-packages|\.py\b|/home/|/tmp/|0x[0-9a-f]{6}", r.text), r.text


NAN_BODIES = [("/api/flight/takeoff", '{"alt": 10, "confirm": NaN}'), ("/api/simulator/start", '{"lat": NaN, "lon": 1}'),
              ("/api/flight/arm", '{"arm": NaN}'), ("/api/replay/control", '{"action": "seek", "value": Infinity}')]


@pytest.mark.parametrize("path,body", NAN_BODIES)
def test_nan_in_a_refused_field(client, connect, path, body):
    connect()
    assert client.post(path, content=body, headers={**seen(client=A), "Content-Type": "application/json"}).status_code == 422


@pytest.mark.parametrize("path,body", NAN_BODIES)
def test_nan_in_a_refused_field_sends_nothing(client, connect, path, body):
    v = connect()
    assert client.post(path, content=body, headers={**seen(client=A), "Content-Type": "application/json"}).status_code >= 400
    assert v.sent == [] and not main.SIM.busy


# ------------------------------------------------------------------ start and end of the server
def test_shutdown_closes_everything(monkeypatch):
    done = []
    for obj, name in ((DOOR, "close"), (REPLAY, "stop"), (main.SIM, "stop")):
        monkeypatch.setattr(obj, name, lambda n=type(obj).__name__: done.append(n))
    with TestClient(app):
        assert done == [] and DOOR.port_open is None
    assert sorted(done) == ["ObserverDoor", "Replay", "Simulator"]


@pytest.mark.parametrize("on", [False, True])
def test_observer_door_after_a_restart(monkeypatch, on):
    opened = []
    monkeypatch.setattr(DOOR, "open", lambda: opened.append(1))
    SETTINGS.force(observers=on)
    with TestClient(app):
        assert opened == [1] * on


def test_busy_observer_port_does_not_stop_the_server(monkeypatch, capsys):
    def busy():
        raise safety.SafetyError("port 8090 is busy")
    monkeypatch.setattr(DOOR, "open", busy)
    SETTINGS.force(observers=True)
    with TestClient(app, base_url="http://127.0.0.1:8080") as c:
        assert c.get("/api/version").status_code == 200
    assert "port 8090 is busy" in capsys.readouterr().out


def test_browser_helper_reports_server_errors_as_500(monkeypatch):
    monkeypatch.setattr(main.FLIGHT, "status_values", lambda: 1 / 0)
    r = browser().get("/api/flight/status")
    assert r.status_code == 500 and r.text == "Internal Server Error"
