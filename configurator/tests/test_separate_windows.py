"""Panels in separate windows (second monitor): the list of windows, and that a lone window never counts as the operator."""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.safety import PRESENCE

WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")
KNOWN = ["map", "hud", "quick", "actions", "camera"]


def js(tmp_path, code):
    """Runs a few lines with the functions of winstore.js and returns what they print as JSON."""
    if not NODE and not os.environ.get("CI"):
        pytest.skip("node is not installed")
    (tmp_path / "winstore.mjs").write_text((WEB / "winstore.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "t.mjs").write_text('import * as w from "./winstore.mjs";\nconst K = ' + json.dumps(KNOWN) + f";\nconsole.log(JSON.stringify({code}));", encoding="utf-8")
    p = subprocess.run([NODE, "t.mjs"], cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.mark.parametrize("stored, kept", [
    ({"hud": ["hud"], "shared": ["quick", "actions"]}, {"hud": ["hud"], "shared": ["quick", "actions"]}),
    ({"hud": ["hud"], "shared": ["hud", "quick"]}, {"shared": ["hud", "quick"]}),              # a panel is in one window only
    ({"hud": ["quick"], "evil": ["hud"], "shared": ["nope", 5, None, "quick", "quick"]}, {"shared": ["quick"]}),
    ([], {}), (None, {}), ("x", {}), ({"shared": "hud"}, {}), ({"hud": []}, {}),
])
def test_damaged_window_list(stored, kept, tmp_path):
    assert js(tmp_path, f"w.cleanStore({json.dumps(stored)}, K)") == kept


def test_panels_move_between_windows(tmp_path):
    start = json.dumps({"hud": ["hud"], "shared": ["quick"]})
    assert js(tmp_path, f'w.assign({start}, "shared", ["quick", "hud"])') == {"shared": ["quick", "hud"]}
    assert js(tmp_path, f'w.assign({start}, "quick", ["quick"])') == {"hud": ["hud"], "quick": ["quick"]}
    assert js(tmp_path, f'w.release({start}, ["hud"])') == {"shared": ["quick"]}
    assert js(tmp_path, f'w.placed({start}, new Set(["shared"]))') == {"quick": "shared"}      # the other window is closed: panel is at home


@pytest.mark.parametrize("n", range(1, 6))
def test_panels_fill_the_window_without_overlap(n, tmp_path):
    t = js(tmp_path, f"w.tile(K.slice(0, {n}))")
    assert len(t) == n
    if n == 1:
        assert t == {"map": {"mode": "bg"}}
        return
    assert sum(r["w"] * r["h"] for r in t.values()) == pytest.approx(1)
    assert all(r["x"] >= 0 and r["x"] + r["w"] <= 1.0001 and r["y"] + r["h"] <= 1.0001 for r in t.values())
    rs = list(t.values())
    for i, a in enumerate(rs):
        for b in rs[i + 1:]:
            over = max(0, min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])) * max(0, min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]))
            assert over < 1e-6


def test_a_lone_window_does_not_keep_the_heartbeat_alive(monkeypatch):
    """If the flight screen is closed and only a separate window is left, the vehicle has to notice that its operator is gone."""
    c = TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), headers={"X-GCS-Request": "1", "X-GCS-Client": "b" * 32})
    monkeypatch.setattr(PRESENCE, "_last", time.monotonic() - 60)
    assert c.get("/api/flight?observer=1").status_code == 200 and not PRESENCE.active()
    assert c.get("/api/flight").status_code == 200 and PRESENCE.active()
    # the page asks that way: every poll goes through mainAlive()
    fly = (WEB / "fly.js").read_text(encoding="utf-8")
    assert 'const stateUrl = () => (mainAlive() ? "/api/flight" : "/api/flight?observer=1");' in fly
    assert fly.count('"/api/flight"') == 1 and len(re.findall(r"api\(stateUrl\(\), \{ timeout", fly)) == 2      # poll, and after a question
