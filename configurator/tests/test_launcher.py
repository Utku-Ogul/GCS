"""The start program of the packages, run from source. The same checks run on the finished packages in CI (gcs --self-test)."""
import os
import re
import signal
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from app import launcher, platform_files as pf
from app.version import version_info
from platform_checks import assert_private

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "Ground Station \u00e7\u011f\u0131\u015f"         # a user name with a space and letters outside the old code pages


@pytest.fixture
def env(tmp_path):
    home = tmp_path / FOLDER
    home.mkdir()
    e = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local"), "GCS_DATA_DIR": str(home / "data")}
    for k in ("GCS_SETTINGS_FILE", "GCS_SIGNING_FILE", "GCS_LOG_DIR", "PYTHONUTF8", "PYTHONIOENCODING"):
        e.pop(k, None)
    return e


def start(env, *args):
    return subprocess.Popen([sys.executable, "-m", "app.launcher", "--no-browser", *args], cwd=ROOT, env=env, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if pf.WINDOWS else 0)


def stop(p):
    """Ctrl+C on Linux; on Windows a process group receives Ctrl+Break instead."""
    p.send_signal(signal.CTRL_BREAK_EVENT if pf.WINDOWS else signal.SIGINT)
    return p.communicate(timeout=20)[0]


def test_self_test_passes():
    r = subprocess.run([sys.executable, "-m", "app.launcher", "--self-test"], cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(re.findall(r"(?m)^ok ", r.stdout)) == 8 and "FAIL" not in r.stdout


def test_self_test_refuses_to_touch_real_files():
    """In this process the real file locations are loaded already."""
    with pytest.raises(RuntimeError, match="process of its own"):
        launcher.self_test()


def test_version_option():
    r = subprocess.run([sys.executable, "-m", "app.launcher", "--version"], cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60)
    assert r.stdout.strip() == version_info()["build"]


def test_start_save_stop(env):
    """A real start in a profile folder with spaces and Turkish letters, a saved build, a clean stop, and the port is free again."""
    p = start(env, "--port", "0")
    try:
        first = p.stdout.readline()
        url = re.search(r"http://127\.0\.0\.1:(\d+)", first)
        assert url, first + p.stdout.read()
        with urllib.request.urlopen(url[0] + "/api/version", timeout=15) as r:
            assert r.status == 200
        req = urllib.request.Request(url[0] + "/api/builds/Survey", method="PUT", data=b'{"name": "Survey"}',
                                     headers={"X-GCS-Request": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            assert r.status == 200
    finally:
        out = stop(p)
    assert "Traceback" not in out, out
    if not pf.WINDOWS:              # Windows reports "ended by Ctrl+Break" as the exit status after the clean stop
        assert p.returncode == 0
    f = Path(env["GCS_DATA_DIR"]) / "builds" / "Survey.json"
    assert f.is_file()
    assert_private(f)
    s = launcher.listen("127.0.0.1", int(url[1]))
    s.close()


def test_port_in_use_is_explained(env):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        p = start(env, "--port", str(busy.getsockname()[1]))
        out = p.communicate(timeout=60)[0]
    assert p.returncode == 1 and "--port" in out and "Traceback" not in out, out


@pytest.mark.parametrize("args", [["--port", "70000"], ["--port", "x"], ["--unknown"]])
def test_wrong_options(args):
    with pytest.raises(SystemExit) as e:
        launcher.main(args)
    assert e.value.code == 2


def test_other_programs_do_not_get_our_libraries(monkeypatch):
    """A browser or simulator started by the packaged Linux program."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(pf, "WINDOWS", False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/package/_internal")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    assert "LD_LIBRARY_PATH" not in pf.child_env()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    assert pf.child_env()["LD_LIBRARY_PATH"] == "/usr/local/lib"
    monkeypatch.setattr(sys, "frozen", False)
    assert pf.child_env()["LD_LIBRARY_PATH"] == "/package/_internal"
