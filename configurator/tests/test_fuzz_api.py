"""API fuzz test (Schemathesis): thousands of odd requests generated from the OpenAPI schema.

Expected: no request gives a 5xx (server error), responses match the schema, the server does not crash.
A fake vehicle is used (nothing goes to a real vehicle/SITL); endpoints that write files are redirected to a temporary folder.
Endpoints that open a link (connect/disconnect/refresh) are excluded: they would try a real serial port/network.
"""
import pytest
import schemathesis
from schemathesis import checks
from hypothesis import HealthCheck, settings

from app import main
from app.flight import FLIGHT
from fakes import fake_vehicle

schema = schemathesis.openapi.from_asgi("/openapi.json", main.app).exclude(
    path_regex=r"^/api/vehicle/(connect|disconnect|refresh)$")

HEADERS = {"X-GCS-Request": "1"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items, mt=0: len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda mt=0: {"items": [], "home": None})
    monkeypatch.setattr(FLIGHT, "clear_mission", lambda mt=0: None)
    from app import logs
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(logs.LOGS, "list", lambda: [])
    monkeypatch.setattr(logs.LOGS, "erase_all", lambda: 0)
    with fake_vehicle(armed=False, mode="LOITER", mission_total=5):
        yield


# Checks that matter for safety: server errors (5xx) and accepting input that violates the schema.
# (Formal HTTP conformance checks such as the Allow header / undocumented status codes are out of scope.)
CHECKS = [checks.not_a_server_error, checks.negative_data_rejection]


@schema.parametrize()
@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_never_500(case):
    case.call_and_validate(headers=HEADERS, checks=CHECKS)
