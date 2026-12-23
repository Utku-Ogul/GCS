"""Who may talk to the server: host names, addresses, token, origin and the CSRF header."""
import pytest

from app import safety

OK_HEADERS = {"host": "127.0.0.1:8080", "x-gcs-request": "1"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("GCS_TOKEN", raising=False)
    monkeypatch.delenv("GCS_ALLOWED_HOSTS", raising=False)


def code(method="GET", path="/api/flight", ip="127.0.0.1", **headers):
    h = {k.replace("_", "-"): v for k, v in headers.items() if v is not None}
    r = safety.check_request(method, path, h, ip)
    if r is not None:
        assert r[1].strip()
    return r and r[0]


@pytest.mark.parametrize("addr", ["127.0.0.1", "127.0.0.2", "127.255.255.254", "::1", "0:0:0:0:0:0:0:1", "localhost", "testclient"])
def test_this_computer(addr):
    assert safety.is_loopback(addr) is True


@pytest.mark.parametrize("addr", [None, "", "0.0.0.0", "::", "126.255.255.255", "128.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.5", "169.254.1.1",
                                  "8.8.8.8", "::2", "fe80::1", "fc00::1", "2001:db8::1", "::ffff:192.168.1.5", "::ffff:10.0.0.1",
                                  "127.0.0.1.evil.com", "127.1", "0177.0.0.1", "2130706433", "127.0.0.256", "127.0.0.1:80", " 127.0.0.1", "[::1]",
                                  "localhost.evil.com", "LOCALHOST", "not an address"])
def test_not_this_computer(addr):
    """Private networks count as foreign, and anything unreadable too."""
    assert safety.is_loopback(addr) is False


@pytest.mark.parametrize("host", ["localhost", "LocalHost:8080", "127.0.0.1", "127.0.0.1:8080", "[::1]", "[::1]:8080", "::1", " localhost "])
def test_local_host_names(host):
    assert code(host=host) is None


@pytest.mark.parametrize("host", [None, "", " ", ":8080", "evil.com", "evil.com:8080", "localhost.evil.com", "127.0.0.1.nip.io", "evil.com:127.0.0.1",
                                  "localhost,evil.com", "localhost evil.com", "0.0.0.0", "192.168.1.5:8080", "[::2]:80", "[::1", "[", "::2",
                                  "[::ffff:127.0.0.1]", "localhost:80:90", "localhost."])
def test_foreign_host_names_refused_first(host):
    """421 before everything else: a rebound name must not even learn whether a token exists."""
    for method in ("GET", "POST"):
        assert code(method, host=host, x_gcs_request="1") == 421


def test_extra_hosts_from_the_environment(monkeypatch):
    monkeypatch.setenv("GCS_ALLOWED_HOSTS", " Drone.LAN , ,gcs.local,")
    assert safety.allowed_hosts() >= {"drone.lan", "gcs.local", "localhost"} and "" not in safety.allowed_hosts()
    assert code(host="drone.lan:8080") is None and code(host="GCS.local") is None
    assert code(host="lan") == 421 and code(host="x.drone.lan") == 421 and code(host="") == 421


@pytest.mark.parametrize("ip", ["192.168.1.5", "10.0.0.1", "::ffff:192.168.1.5", "fe80::1", None, "garbage"])
@pytest.mark.parametrize("token,headers,expected", [
    (None, {}, 403), ("", {}, 403), ("", {"x_gcs_token": ""}, 403), (None, {"authorization": "Bearer None"}, 403),
    ("s3cret", {}, 401), ("s3cret", {"x_gcs_token": "wrong"}, 401), ("s3cret", {"x_gcs_token": ""}, 401), ("s3cret", {"x_gcs_token": "S3CRET"}, 401),
    ("s3cret", {"authorization": "s3cret"}, 401), ("s3cret", {"authorization": "Basic s3cret"}, 401), ("s3cret", {"authorization": "Bearer "}, 401),
    ("s3cret", {"authorization": "Basic czNjcmV0Og=="}, 401), ("s3cret", {"authorization": "Basic \u00fc"}, 401), ("s3cret", {"authorization": "Basic /w=="}, 401),
    ("s3cret", {"authorization": "Basic OnMzY3JldA=="}, None), ("s3cret", {"authorization": "Digest s3cret"}, 401),
    ("s3cret", {"x_gcs_token": "s3cret"}, None), ("s3cret", {"authorization": "Bearer s3cret"}, None)])
def test_other_computers_need_the_token(monkeypatch, ip, token, headers, expected):
    if token is not None:
        monkeypatch.setenv("GCS_TOKEN", token)
    assert code(ip=ip, host="127.0.0.1", **headers) == expected


def test_token_does_not_replace_the_csrf_rules(monkeypatch):
    monkeypatch.setenv("GCS_TOKEN", "s3cret")
    assert code("POST", ip="10.0.0.1", host="127.0.0.1", x_gcs_token="s3cret") == 403
    assert code("POST", ip="10.0.0.1", host="127.0.0.1", x_gcs_token="s3cret", x_gcs_request="1") is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("value,expected", [("1", None), (None, 403), ("", 403), ("0", 403), ("true", 403), ("1 ", 403), ("11", 403)])
def test_changes_need_the_request_header(method, value, expected):
    assert code(method, host="localhost", x_gcs_request=value) == expected


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_reading_needs_no_request_header(method):
    assert code(method, host="localhost", origin="https://evil.com") is None


@pytest.mark.parametrize("origin,expected", [
    (None, None), ("", None), ("http://localhost:8080", None), ("http://127.0.0.1:8080", None), ("http://[::1]:8080", None), ("HTTP://LOCALHOST", None),
    ("null", 403), ("https://evil.com", 403), ("http://localhost.evil.com", 403), ("http://127.0.0.1.nip.io:8080", 403), ("http://192.168.1.5", 403),
    ("file://", 403), ("http://", 403), ("https://evil.com://localhost", 403), ("chrome-extension://abcdef", 403)])
def test_origin_of_a_change(origin, expected):
    assert code("POST", host="localhost", origin=origin, x_gcs_request="1") == expected


def test_nothing_outside_the_api_changes_anything():
    assert code("POST", path="/index.html", host="localhost") is None
    assert code("POST", path="/api/x", host="localhost") == 403


def test_content_policy_keeps_foreign_code_out():
    rules = {r.split()[0]: r.split()[1:] for r in safety.CSP.split(";")}
    assert rules["default-src"] == ["'self'"] and rules["object-src"] == ["'none'"]
    assert rules["frame-ancestors"] == ["'none'"] and rules["base-uri"] == ["'none'"]
    assert not {"'unsafe-inline'", "'unsafe-eval'", "*", "http:", "https:", "data:"} & set(rules["script-src"])
