"""Everyday use on Windows: consoles with old code pages, Turkish names, a closed window, files in use by several threads.
Everything runs on both systems; where Windows behaves differently the real Windows API is used in the Windows CI jobs."""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, platform_files as pf
from platform_checks import assert_private

ROOT = Path(__file__).resolve().parents[1]
H = {"X-GCS-Request": "1", "X-GCS-Client": "a" * 32}
CONSOLE_FLAGS = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if pf.WINDOWS else {}


def user_env(tmp_path, **more):
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "LOCALAPPDATA": str(tmp_path / "local"),
           "GCS_DATA_DIR": str(tmp_path / "Kullan\u0131c\u0131 \u015e\u00fckr\u00fc"), **more}
    for k in ("GCS_SETTINGS_FILE", "GCS_SIGNING_FILE", "GCS_LOG_DIR", "PYTHONUTF8", "LC_ALL"):
        env.pop(k, None)
    return env


def alive(pid: int) -> bool:
    if pf.WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, timeout=30).stdout
        return f'"{pid}"'.encode() in out
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def gone(pid: int, seconds=15) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.2)
    return False


# ---------------------------------------------------------------- console
@pytest.mark.parametrize("codepage", ["cp437", "cp857", "cp1252", "cp1254", "utf-8"])
def test_console_with_any_code_page(codepage, tmp_path):
    """Turkish messages and a Turkish folder name on a console that may not know the letters: readable, never a crash."""
    env = user_env(tmp_path, PYTHONIOENCODING=codepage, LANG="tr_TR.UTF-8")
    p = subprocess.Popen([sys.executable, "-m", "app.launcher", "--no-browser", "--port", "0"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, **CONSOLE_FLAGS)
    try:
        lines = [p.stdout.readline() for _i in range(3)]
    finally:
        p.kill()
        rest = p.communicate(timeout=20)[0]
    text = b"".join(lines).decode(codepage)
    assert b"Traceback" not in b"".join(lines) + rest and "http://127.0.0.1:" in text and "Ctrl+C" in text, text
    if codepage in ("cp857", "cp1254", "utf-8"):               # the Turkish code pages show every letter
        assert "Kullan\u0131c\u0131 \u015e\u00fckr\u00fc" in text and "pencereyi kapat\u0131n" in text


# ---------------------------------------------------------------- the window is closed while the simulator runs
SERVER = """
import subprocess, sys
from pathlib import Path
from app import launcher, simulator as sim
grandchild = "import time; time.sleep(120)"
child = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', %r]);"
         "open(sys.argv[1], 'w', encoding='utf-8').write(str(p.pid)); time.sleep(120)" % grandchild)
if sys.platform != "win32":          # the real program replaces itself on Linux and has no child
    child = "import os, sys, time; open(sys.argv[1], 'w', encoding='utf-8').write(str(os.getpid())); time.sleep(120)"
sim.find_program = lambda vehicle: Path(sys.executable)
sim.command_line = lambda *a: [sys.executable, "-c", child, sys.argv[1]]
sys.exit(launcher.main(["--no-browser", "--port", "0"]))
"""


@pytest.mark.parametrize("how", ["window closed", "ended normally"])
def test_simulator_ends_with_the_program(how, tmp_path):
    """Closing the window must not leave a simulator running in the background, also after a reboot of the simulated vehicle
    (on Windows it then lives in a child process of the one we started)."""
    note = tmp_path / "pid.txt"
    p = subprocess.Popen([sys.executable, "-c", SERVER, str(note)], cwd=ROOT, env=user_env(tmp_path), encoding="utf-8", errors="replace",
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **CONSOLE_FLAGS)
    pid = None
    try:
        url = re.search(r"http://127\.0\.0\.1:\d+", p.stdout.readline())[0]
        req = urllib.request.Request(url + "/api/simulator/start", data=b"{}", headers={**H, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            assert r.status == 200
        end = time.monotonic() + 20
        while time.monotonic() < end and not (note.exists() and note.read_text(encoding="utf-8")):
            time.sleep(0.1)
        pid = int(note.read_text(encoding="utf-8"))
        assert alive(pid)
        if how == "window closed":
            p.kill() if pf.WINDOWS else p.send_signal(signal.SIGHUP)       # Windows ends the program without asking
        else:
            p.send_signal(signal.CTRL_BREAK_EVENT if pf.WINDOWS else signal.SIGINT)
        p.communicate(timeout=30)
        assert gone(pid), "the simulator is still running"
    finally:
        p.kill()
        p.communicate(timeout=20)
        if pid and alive(pid):
            os.kill(pid, signal.SIGTERM)


# ---------------------------------------------------------------- files
def test_builds_with_turkish_names(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    c = TestClient(main.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 5000), headers=H)
    names = ["\u00c7\u0131\u011f\u0131r-01", "\u015eahin \u0130HA"]
    for n in names:
        assert c.put("/api/builds/" + urllib.request.quote(n), json={"name": n}).status_code == 200
    assert sorted(c.get("/api/builds").json()) == sorted(names)
    for n in names:
        assert c.get("/api/builds/" + urllib.request.quote(n)).json()["name"] == n
        assert c.delete("/api/builds/" + urllib.request.quote(n)).status_code == 200
    assert c.get("/api/builds").json() == []


def test_reader_never_sees_half_a_file(tmp_path):
    """One thread saves, two read all the time: always a whole file. Windows refuses to replace a file somebody is reading, so saving
    has to try again."""
    f = tmp_path / "settings.json"
    pf.write_private(f, json.dumps({"n": -1, "fill": "x" * 5000}))
    stop, bad = threading.Event(), []

    def read():
        while not stop.is_set():
            try:
                json.loads(f.read_text(encoding="utf-8"))
            except PermissionError:
                pass                                                # Windows, for the moment of the replacement
            except Exception as e:  # noqa: BLE001
                bad.append(repr(e))
            time.sleep(0.002)
    readers = [threading.Thread(target=read) for _i in range(2)]
    for t in readers:
        t.start()
    try:
        for n in range(100):
            pf.write_private(f, json.dumps({"n": n, "fill": "x" * 5000}))
    finally:
        stop.set()
        for t in readers:
            t.join()
    assert not bad and json.loads(f.read_text(encoding="utf-8"))["n"] == 99
    assert_private(f)
    assert [x.name for x in tmp_path.iterdir()] == ["settings.json"]
