"""RT-02 (stale-view bypass) and RT-03 (presence keepalive via cross-origin GET).

Both assert the SECURE behaviour and FAIL today. State is restored via fixtures.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.safety import PRESENCE
from fakes import fake_vehicle

H = {"X-GCS-Request": "1"}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


@pytest.fixture(autouse=True)
def _restore_presence():
    saved = PRESENCE._last
    try:
        yield
    finally:
        PRESENCE._last = saved


def _post(c, path, body=None, headers=None):
    return c.post(path, json=body or {}, headers={**H, **(headers or {})})


def test_rt03_presence_not_refreshed_without_app_header(client):
    """RT-03: a bare cross-origin GET (e.g. <img src=...>) that does NOT carry the
    app's X-GCS-Request header must not keep the operator 'present' / the GCS
    heartbeat alive. The real UI sends X-GCS-Request on every GET (util.js), so
    requiring it here does not break the app."""
    PRESENCE._last = None
    client.get("/api/flight")  # no X-GCS-Request header, like a foreign-tab <img>/no-cors GET
    assert not PRESENCE.active(), "cross-origin GET without app header kept operator present"


def test_rt02_stale_view_required_for_dangerous_command(client):
    """RT-02: omitting the X-GCS-Seen-* freshness headers must not silently pass a
    non-safe-mode command. A client that provides no proof of a fresh view should
    be treated as stale."""
    with fake_vehicle(armed=True, mode="AUTO", alt=30) as mav:
        r = _post(client, "/api/flight/mode", {"mode": "GUIDED"})  # no seen headers at all
        assert r.status_code == 409, "mode change accepted with no freshness proof"
        assert not [s for s in mav.sent if s[0] == "command_long_send"]
