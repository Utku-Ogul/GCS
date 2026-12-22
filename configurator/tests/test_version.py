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
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "version.py"), "check"], capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr


def test_release_notes_name_the_packages():
    """The file names in the notes, the build script and the release workflow must be the same."""
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "version.py"), "downloads", "v1.2.3"], capture_output=True, encoding="utf-8")
    for name in ("GCS-1.2.3-windows-x64.zip", "GCS-1.2.3-linux-x86_64.tar.gz", "SHA256SUMS.txt", "gcs-v1.2.3.tar.gz"):
        assert name in r.stdout, r.stderr
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for name in ("GCS-$version-windows-x64.zip", "GCS-$version-linux-x86_64.tar.gz", "SHA256SUMS.txt", "gcs-$TAG.tar.gz"):
        assert name in release


def test_ci_gate():
    """The ruleset of main requires "All checks": it must depend on every other job, and actions are pinned by commit."""
    import yaml
    flows = ROOT / ".github" / "workflows"
    ci = yaml.safe_load((flows / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert ci["all-checks"]["name"] == "All checks" and ci["all-checks"]["if"] == "always()"
    assert set(ci["all-checks"]["needs"]) == set(ci) - {"all-checks"}
    assert ci["configurator"]["strategy"]["matrix"]["os"] == ["ubuntu-latest", "windows-latest"]
    for f in flows.glob("*.yml"):
        text = f.read_text(encoding="utf-8")
        for use in re.findall(r"uses: (\S.*)", text):
            assert use.startswith("./") or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v[\d.]+", use), f"{f.name}: {use}"
        writers = [name for name, job in yaml.safe_load(text)["jobs"].items() if "write" in (job.get("permissions") or {}).values()]
        assert writers == (["publish"] if f.name == "release.yml" else []), f.name
        assert yaml.safe_load(text)["permissions"] == {"contents": "read"}, f.name
