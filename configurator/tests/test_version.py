"""Version metadata: one source of truth (VERSION) mirrored everywhere."""
import re
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.version import VERSION, read_version

ROOT = Path(__file__).resolve().parent.parent.parent


def test_version_endpoint_matches_version_file():
    r = TestClient(app, base_url="http://127.0.0.1:8080").get("/api/version").json()
    assert r["version"] == read_version() == VERSION
    assert re.match(r"^v\d+\.\d+\.\d+", r["build"])
    assert app.version == VERSION


def test_repository_versions_are_consistent():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "version.py"), "check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
