"""Languages: English is the source, Turkish comes from the locale files; both must behave the same."""
import copy
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.i18n import LANG, _
from app.main import app
from app.rules import generate
from test_rules import BASE

ROOT = Path(__file__).resolve().parent.parent
HDR = {"X-GCS-Request": "1"}


@pytest.fixture
def turkish():
    token = LANG.set("tr")
    yield
    LANG.reset(token)


def test_translations_complete():
    """No missing translation, no Turkish text outside the locale files."""
    r = subprocess.run([sys.executable, "tools/i18n_check.py"], cwd=ROOT, capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout


def test_server_message_follows_header():
    with TestClient(app, base_url="http://127.0.0.1:8080") as c:
        def msg(lang):
            r = c.post("/api/flight/arm", json={"arm": True}, headers={**HDR, "X-GCS-Lang": lang})
            assert r.status_code >= 400
            return r.text
        en, tr = msg("en"), msg("tr")
        assert en != tr
        assert msg("xx") == en                       # unknown language -> English


def test_unknown_placeholder_names_are_free():
    assert _("{msg}", msg="x") == "x"                # a parameter may be called msg


def _alerts(build):
    r = generate(build, {"initial_tune": True, "failsafes": True})
    return r, [(a["level"], a["blocking"], a["step"]) for a in r["alerts"]]


def test_same_result_in_both_languages(turkish):
    """Parameters, warning levels and the wizard step of each warning do not depend on the language."""
    base = copy.deepcopy(BASE)
    builds = [base, {}, {k: v for k, v in base.items() if k not in ("gps", "rc_receiver", "power_module", "propeller")},
              {**base, "propeller": {**base["propeller"], "diameter_in": 30}},
              {**base, "motor": {**base["motor"], "_overrides": "broken line"}},
              {**base, "motor": {**base["motor"], "max_current_a": 500}}]
    for b in builds:
        LANG.set("tr")
        tr, tr_steps = _alerts(b)
        LANG.set("en")
        en, en_steps = _alerts(b)
        assert tr_steps == en_steps
        assert [(p["name"], p["value"]) for p in tr["params"]] == [(p["name"], p["value"]) for p in en["params"]]
        if en["alerts"]:
            assert [a["msg"] for a in tr["alerts"]] != [a["msg"] for a in en["alerts"]]
