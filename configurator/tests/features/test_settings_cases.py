"""link_security.yaml, area "settings": the on/off switches of the Security screen."""
import json

import pytest

from app import link
from app.settings import DEFAULTS, SETTINGS, Settings
from fakes import fake_vehicle
from platform_checks import assert_private
from feature_utils import A, B, hdr

GUARDS = ("local_only", "source_lock", "flood_guard")


def put(client, changes, confirm=False, who=A):
    return client.post("/api/settings", json={"changes": changes, "confirm": confirm}, headers=hdr(who))


def values(client, who=A):
    return client.get("/api/settings", headers=hdr(who)).json()["values"]


@pytest.mark.parametrize("name", GUARDS)
def test_switches_independent(client, name):
    assert put(client, {name: False}, confirm=True).status_code == 200
    v = values(client)
    assert {k: v[k] for k in GUARDS} == {k: k != name for k in GUARDS}


@pytest.mark.parametrize("name", GUARDS + ("operator_lock",))
def test_off_requires_confirmation(client, name):
    r = put(client, {name: False})
    assert r.status_code == 409 and r.json()["detail"]["need_confirm"] is True
    assert values(client)[name] is True


def test_on_needs_no_confirmation(client):
    SETTINGS.force(local_only=False, source_lock=False, flood_guard=False)
    for name in GUARDS:
        assert put(client, {name: True}).status_code == 200
    assert all(values(client)[k] for k in GUARDS)


def test_settings_armed_refusal(client):
    SETTINGS.force(flood_guard=False)
    with fake_vehicle(armed=True):
        assert put(client, {"source_lock": False}, confirm=True).status_code == 409
        assert put(client, {"flood_guard": True}, confirm=True).status_code == 409
        v = values(client)
    assert v["source_lock"] is True and v["flood_guard"] is False


def test_settings_restart_persistence(client):
    assert put(client, {"local_only": False}, confirm=True).status_code == 200
    assert put(client, {"flood_guard": False}, confirm=True).status_code == 200
    again = Settings(SETTINGS.path)
    assert (again.get("local_only"), again.get("flood_guard"), again.get("source_lock")) == (False, False, True)
    assert_private(SETTINGS.path)


@pytest.mark.parametrize("content", [None, "", "{broken", "[1,2]", '{"source_lock": "no", "local_only": 0, "max_observers": 99}',
                                     "\x00\xff"])
def test_settings_invalid_file_defaults(content):
    SETTINGS.path.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.path.write_text(json.dumps({k: False for k in GUARDS}), encoding="utf-8")
    if content is None:
        SETTINGS.path.unlink()
    else:
        SETTINGS.path.write_text(content, encoding="utf-8")
    s = Settings(SETTINGS.path)
    assert s.all() == DEFAULTS
    SETTINGS.reload()
    c = link.open_link("udpin:0.0.0.0:0", 57600)
    assert c.port.getsockname()[0] == "127.0.0.1"
    c.close()


@pytest.mark.parametrize("changes", [
    {"local_only": False, "extra_switch": False}, {"source_lock": False, "flood_guard": "false"},
    {"flood_guard": 0}, {"flood_guard": None}, {"max_observers": 0}, {"max_observers": 11}, {"max_observers": True}, {}])
def test_settings_invalid_updates_atomic(client, changes):
    before = values(client)
    assert put(client, changes, confirm=True).status_code == 422
    assert values(client) == before


def test_settings_observer_forbidden(client):
    """A second browser without control; the read-only observer port is covered in test_operator_cases.py."""
    SETTINGS.force(flood_guard=False)
    client.get("/api/flight", headers=hdr(A))
    assert put(client, {"source_lock": False}, True, B).status_code == 423
    assert put(client, {"flood_guard": True}, True, B).status_code == 423
    assert values(client)["source_lock"] is True and values(client)["flood_guard"] is False
    assert put(client, {"flood_guard": True}).status_code == 200


def test_unwritable_settings_file_reports_an_error(client, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(SETTINGS, "path", tmp_path / "file" / "settings.json")
    r = put(client, {"source_lock": False}, True)
    assert r.status_code == 500 and SETTINGS.get("source_lock") is True
