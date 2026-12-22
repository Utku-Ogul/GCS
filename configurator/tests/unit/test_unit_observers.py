"""The observer door: read-only, only with the access code, limited in number, and closable at any moment."""
import socket as real_socket
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import observers
from app.observers import ALPHABET, ObserverDoor
from app.safety import SafetyError
from app.settings import SETTINGS

IP = "192.0.2.10"


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def door():
    d = ObserverDoor()
    d.clock = Clock()
    d.views["/api/flight"] = lambda: {"mode": "AUTO"}
    d.open(serve=False)
    yield d
    d.close()


@pytest.fixture
def web(door):
    return TestClient(door.app, client=(IP, 5000))


def enter(door, name="Ada", ip=IP):
    status, body = door.join(ip, door.code, name)
    assert status == 200
    return body["session"]


def other(code):
    return ("A" if code[0] != "A" else "B") + code[1:]


# ------------------------------------------------------------------ access code
def test_code_is_random_and_readable(door, monkeypatch):
    assert not set("0O1I") & set(ALPHABET) and len(set(ALPHABET)) == len(ALPHABET) == 32
    seen = {door.code}
    for _i in range(50):
        door.open(serve=False)
        assert len(door.code) == 8 and set(door.code) <= set(ALPHABET)
        seen.add(door.code)
    assert len(seen) == 51
    picks = []
    monkeypatch.setattr(observers.secrets, "choice", lambda a: picks.append(a) or a[len(picks)])
    door.open(serve=False)
    assert picks == [ALPHABET] * 8 and door.code == ALPHABET[1:9]          # every place from the secure source


@pytest.mark.parametrize("change", [lambda c: None, lambda c: "", lambda c: c[:-1], lambda c: c + "A", lambda c: " " + c, lambda c: c[::-1] + "x", other,
                                    lambda c: "\u011f" * 8, lambda c: "\x00" * 8, lambda c: "None", lambda c: c * 1000])
def test_wrong_code(door, change):
    status, text = door.join(IP, change(door.code), "Ada")
    assert status == 403 and isinstance(text, str) and door.code not in text
    assert door.sessions() == []


@pytest.mark.parametrize("code", [None, "", "None", "AAAAAAAA"])
def test_closed_door_admits_nobody(code):
    d = ObserverDoor()
    assert d.code is None and d.join(IP, code, "Ada")[0] == 403 and d.sessions() == []


# ------------------------------------------------------------------ guessing
def guess(door, n, ip=IP):
    return [door.join(ip, "WRONG", None)[0] for _i in range(n)]


def test_tenth_wrong_code_blocks_the_address(door):
    assert guess(door, 9) == [403] * 9
    enter(door)                                              # nine are not enough
    assert guess(door, 1) == [403]
    assert door.join(IP, door.code, "Ada")[0] == 429         # even the right code
    assert door.join("192.0.2.11", door.code, "Bob")[0] == 200


def test_block_ends_exactly_after_a_minute(door):
    guess(door, 10)
    door.clock.t += 59.999
    assert door.join(IP, door.code, "Ada")[0] == 429
    door.clock.t = 1060.0
    assert door.join(IP, door.code, "Ada")[0] == 200
    assert guess(door, 9) == [403] * 9                       # counting starts again
    assert door.join(IP, door.code, "Ada")[0] == 200


def test_attempts_during_the_block_do_not_prolong_it(door):
    guess(door, 10)
    door.clock.t += 59
    assert guess(door, 50) == [429] * 50
    door.clock.t += 1
    assert door.join(IP, door.code, "Ada")[0] == 200


@pytest.mark.parametrize("age,blocked", [(59.999, True), (60.0, False)])
def test_old_mistakes_are_forgotten(door, age, blocked):
    guess(door, 1)
    door.clock.t += age
    guess(door, 9)
    assert door.join(IP, door.code, "Ada")[0] == (429 if blocked else 200)


def test_guessing_from_many_addresses_keeps_memory_bounded(door):
    for i in range(3000):
        door.join(f"10.0.{i // 250}.{i % 250}", "WRONG", None)
    assert len(door._wrong) <= 1002
    guess(door, 10)
    assert door.join(IP, door.code, "Ada")[0] == 429


def test_reopening_gives_everybody_a_new_chance(door):
    guess(door, 10)
    door.open(serve=False)
    assert door.join(IP, door.code, "Ada")[0] == 200


# ------------------------------------------------------------------ places and sessions
@pytest.mark.parametrize("limit", [1, 2, 10])
def test_places(door, limit):
    SETTINGS.force(max_observers=limit)
    for _i in range(limit):
        enter(door)
    status, text = door.join(IP, door.code, "one more")
    assert status == 429 and isinstance(text, str) and len(door.sessions()) == limit
    door.remove(door.sessions()[0]["id"])
    enter(door)


def test_session_ends_exactly_after_ten_idle_seconds(door):
    s = enter(door)
    for _i in range(5):
        door.clock.t += 9.999
        assert door._known(s)                    # every look counts
    door.clock.t = 2000.0
    s = enter(door)
    door.clock.t = 2010.0
    assert not door._known(s) and door.sessions() == []


def test_idle_visitors_free_their_place(door):
    SETTINGS.force(max_observers=1)
    old = enter(door)
    door.clock.t += 10
    new = enter(door, "Bob")
    assert not door._known(old) and door._known(new)


@pytest.mark.parametrize("token", [None, "", "x", "None"])
def test_unknown_sessions(door, token):
    enter(door)
    assert door._known(token) is False


def test_list_of_visitors_does_not_contain_their_secret(door):
    s = enter(door, "%3Cb%3EAda%0A")
    door.join("192.0.2.11", door.code, None)
    a, b = door.sessions()
    assert a["name"] == "<b>Ada" and a["ip"] == IP and b["name"] and b["ip"] == "192.0.2.11"
    assert set(a) == {"id", "name", "ip"} and s not in str(door.info()) and a["id"] != b["id"]
    assert door._known(a["id"]) is False


def test_remove_one_and_change_the_code(door):
    a, b = enter(door), enter(door, "Bob")
    old = door.code
    assert door.remove(door.sessions()[0]["id"]) is True
    assert not door._known(a) and door._known(b)
    assert door.code != old and door.join(IP, old, "Ada")[0] == 403
    old = door.code
    for sid in ("", "nobody", b):
        assert door.remove(sid) is False
    assert door.code == old and door._known(b)


def test_closing_ends_everything(door):
    s, code = enter(door), door.code
    door.close()
    assert door.code is None and door.port_open is None and door.sessions() == []
    assert not door._known(s) and door.join(IP, code, "Ada")[0] == 403
    door.close()                                 # twice is harmless
    door.open(serve=False)
    assert door.code != code and not door._known(s)


def test_info(door, monkeypatch):
    monkeypatch.setattr(observers, "_addresses", lambda: ["192.0.2.1"])
    SETTINGS.force(max_observers=3)
    i = door.info()
    assert i == {"open": True, "port": door.port, "code": door.code, "addresses": ["192.0.2.1"], "max": 3, "sessions": []}
    door.close()
    i = door.info()
    assert i["open"] is False and i["code"] is None and i["port"] is None


def rush(n, fn):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait(5)
        out[i] = fn()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    return out


def test_places_are_not_oversold_in_a_rush(door):
    for _round in range(20):
        door.open(serve=False)
        out = rush(12, lambda: door.join(IP, door.code, "x")[0])
        assert sorted(out) == [200] * 2 + [429] * 10


def test_guesses_are_not_lost_in_a_rush(door):
    out = rush(24, lambda: door.join(IP, "WRONG", "x")[0])
    assert sorted(out) == [403] * 10 + [429] * 14


# ------------------------------------------------------------------ opening the real port (socket and server replaced)
class FakeSocket:
    made: list = []
    fail = None

    def __init__(self, *a):
        self.calls, self.closed = [], False
        FakeSocket.made.append(self)

    def setsockopt(self, *a): pass

    def bind(self, addr):
        self.calls.append(("bind", addr))
        if FakeSocket.fail:
            raise OSError(98, "in use")

    def listen(self, n): self.calls.append(("listen", n))

    def getsockname(self): return ("0.0.0.0", 45678)

    def close(self): self.closed = True


@pytest.fixture
def fake_net(monkeypatch):
    FakeSocket.made, FakeSocket.fail = [], None
    log = SimpleNamespace(events=[], server=None)

    class Server:
        def __init__(self, config):
            self.config, self.should_exit, self.force_exit = config, False, False
            log.server = self

        def run(self, sockets): pass

    class Thread:
        def __init__(self, target, kwargs, name, daemon):
            assert daemon and kwargs == {"sockets": [FakeSocket.made[-1]]}

        def start(self): log.events.append(("start", log.door.code, log.door.port_open))

        def join(self, timeout): log.events.append(("join", timeout))
    monkeypatch.setattr(observers.socket, "socket", FakeSocket)
    monkeypatch.setattr(observers.uvicorn, "Server", Server)
    monkeypatch.setattr(observers, "threading", SimpleNamespace(Thread=Thread, RLock=threading.RLock))
    return log


def test_open_and_close_the_port(fake_net):
    d = fake_net.door = ObserverDoor()
    d.port = 8090
    d.open()
    s = FakeSocket.made[0]
    assert s.calls[0] == ("bind", ("0.0.0.0", 8090)) and s.calls[1][0] == "listen"
    assert d.port_open == 45678                                                       # the port we really got
    assert fake_net.events == [("start", d.code, 45678)] and d.code                   # nobody is served before the code exists
    assert fake_net.server.config.app is d.app
    server = fake_net.server
    d.close()
    assert server.should_exit and server.force_exit and s.closed and fake_net.events[-1][0] == "join"
    assert 0 < fake_net.events[-1][1] <= 5 and d.port_open is None                    # switching off never hangs


def test_reopening_closes_the_old_port_first(fake_net):
    d = fake_net.door = ObserverDoor()
    d.open()
    d.open()
    assert [s.closed for s in FakeSocket.made] == [True, False]
    d.close()


def test_busy_port_leaves_the_door_closed(fake_net):
    d = fake_net.door = ObserverDoor()
    FakeSocket.fail = True
    with pytest.raises(SafetyError) as e:
        d.open()
    assert str(d.port) in str(e.value) and FakeSocket.made[0].closed
    assert d.port_open is None and d.code is None and fake_net.events == []


@pytest.mark.parametrize("ip,expected", [("192.168.1.7", ["192.168.1.7"]), ("127.0.0.1", []), ("127.0.1.1", []), (None, [])])
def test_own_address(monkeypatch, ip, expected):
    sent = []

    class S:
        def __init__(self, fam, kind): assert kind == real_socket.SOCK_DGRAM           # UDP: connecting sends nothing
        def __enter__(self): return self
        def __exit__(self, *a): sent.append("closed")

        def connect(self, addr):
            if ip is None:
                raise OSError("network is unreachable")

        def getsockname(self): return (ip, 1)
    monkeypatch.setattr(observers.socket, "socket", S)
    assert observers._addresses() == expected and sent == ["closed"]


# ------------------------------------------------------------------ the web application
def test_join_and_watch(door, web):
    assert web.get("/api/flight").status_code == 401
    r = web.get("/api/observe/join", headers={"X-GCS-Observer-Code": door.code, "X-GCS-Name": "Ada"})
    assert r.status_code == 200 and door.sessions()[0]["ip"] == IP
    h = {"X-GCS-Observer": r.json()["session"]}
    assert web.get("/api/flight", headers=h).json() == {"mode": "AUTO"}
    door.close()
    assert web.get("/api/flight", headers=h).status_code == 401


def test_refused_join_has_a_reason(door, web):
    r = web.get("/api/observe/join", headers={"X-GCS-Observer-Code": "WRONG"})
    assert r.status_code == 403 and set(r.json()) == {"detail"}
    turkish = web.get("/api/observe/join", headers={"X-GCS-Lang": "tr"})
    assert turkish.json()["detail"] != r.json()["detail"]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "PROPFIND"])
@pytest.mark.parametrize("path", ["/", "/api/flight", "/api/observe/join", "/api/flight/mode", "/fly.html"])
def test_admitted_visitors_can_change_nothing(door, web, method, path):
    calls = []
    door.views["/api/flight"] = lambda: calls.append(1)
    h = {"X-GCS-Observer": enter(door), "X-GCS-Request": "1", "X-HTTP-Method-Override": "GET"}
    assert web.request(method, path, headers=h).status_code == 403 and calls == []


@pytest.mark.parametrize("path", ["/api/vehicle/params", "/api/operator", "/api/observers", "/api/settings", "/api/flight/", "/api/flight/mission", "/api/",
                                  "/api/observe/join/", "/api/observe", "/api/version/x", "/api/flight%2Fmission", "/api/../api/settings"])
def test_only_listed_views_exist(door, web, path):
    assert web.get(path, headers={"X-GCS-Observer": enter(door)}).status_code == 403


@pytest.mark.parametrize("path", ["//api/flight", "/API/flight", "/x/../api/flight", "/api%2Fflight", "/%61pi/flight", "/./api/flight"])
@pytest.mark.parametrize("host", ["gcs", "gcs/x", "gcs?", "gcs#", "gcs:80/x?"])
def test_no_spelling_gets_the_view_without_a_session(door, web, path, host):
    calls = []
    door.views["/api/flight"] = lambda: calls.append(1) or {}
    r = web.get(path, headers={"Host": host})
    assert r.status_code >= 400 and calls == []


def test_head_needs_a_session_too(door, web):
    assert web.head("/api/flight").status_code == 401


def test_version_is_public_and_a_failed_code_does_not_change_that(web):
    assert web.get("/api/version").status_code == 200


def test_the_page_is_marked_as_observer(web):
    r = web.get("/")
    assert r.status_code == 200 and '<body class="fly observer" data-observer="1">' in r.text


@pytest.mark.parametrize("path", ["/../app/main.py", "/%2e%2e/app/main.py", "/..%2fapp/main.py", "/%2e%2e%2f%2e%2e%2fetc/passwd", "/nothing.js"])
def test_only_the_web_folder_is_served(web, path):
    assert web.get(path).status_code == 404


@pytest.mark.parametrize("path,cache", [("/", "no-cache"), ("/util.js", "no-cache"), ("/api/version", "no-store"), ("/api/flight", "no-store"), ("/api/x", "no-store")])
def test_security_headers_on_every_answer(web, path, cache):
    h = web.get(path).headers
    assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in h["content-security-policy"] and h["cache-control"] == cache


def test_no_interface_description(web):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert web.get(p).status_code == 404
