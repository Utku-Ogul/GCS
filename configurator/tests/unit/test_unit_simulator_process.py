"""Start, stop, crash and state machine of the simulator. No program is started: Popen and the thread are replaced."""
import json
import subprocess
from pathlib import Path

import pytest

from app import simulator as sim
from app.i18n import LANG


class Proc:
    def __init__(self, args=(), **kw):
        self.args, self.kw, self.pid = list(args), kw, 4321
        self.code, self.calls, self.stubborn, self._handle = None, [], False, 77

    def poll(self):
        return self.code

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")
        self.code = -9

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        if self.code is None and self.stubborn:
            raise subprocess.TimeoutExpired("sim", timeout)
        if self.code is None:
            self.code = 0
        return self.code


class Env:
    def __init__(self):
        self.procs, self.jobs, self.ports = [], [], iter(range(40000, 41000))
        self.output = b""
        self.links = []

    def run(self):
        """Executes the background work that start() scheduled."""
        target, args = self.jobs.pop(0)
        target(*args)

    def connect(self, url):
        self.links.append(url)


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env()
    monkeypatch.setenv("GCS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sim, "WINDOWS", False)
    e.jobs_made, e.jobs_closed = [], []
    monkeypatch.setattr(sim.platform_files, "end_with_us", lambda handle: e.jobs_made.append(handle) or "job")
    monkeypatch.setattr(sim.platform_files, "close_job", e.jobs_closed.append)

    def popen(args, **kw):
        kw["stdout"].write(e.output)
        e.procs.append(Proc(args, **kw))
        return e.procs[-1]
    monkeypatch.setattr(sim.subprocess, "Popen", popen)
    monkeypatch.setattr(sim, "start_thread", lambda target, *args: e.jobs.append((target, args)))
    monkeypatch.setattr(sim, "_free_port", lambda: next(e.ports))
    monkeypatch.setattr(sim, "find_program", lambda v: tmp_path / "bin" / v)

    def no_download(*a):
        raise AssertionError("download not expected")
    monkeypatch.setattr(sim, "download", no_download)
    return e


def running(env, **kw):
    s = sim.Simulator()
    s.start(None, None, None, env.connect, **kw)
    env.run()
    assert s.phase == "running", s.status()
    return s


# ---------------------------------------------------------------- state
def test_new_simulator_is_off():
    s = sim.Simulator()
    assert s.status() == {"phase": "off", "progress": 0.0, "error": "", "running": False, "vehicle": None, "model": None, "notes": []}
    assert not s.running and not s.busy and not s.linked("") and not s.linked(None) and s.last_words() == ""


@pytest.mark.parametrize("phase,busy", [("off", False), ("downloading", True), ("starting", True), ("connecting", True), ("running", False), ("failed", False)])
def test_busy_phases(phase, busy):
    s = sim.Simulator()
    s.phase = phase
    assert s.busy is busy


@pytest.mark.parametrize("url,code,other,expected", [
    ("udpin:127.0.0.1:5", None, "udpin:127.0.0.1:5", True), ("udpin:127.0.0.1:5", 0, "udpin:127.0.0.1:5", False),
    ("udpin:127.0.0.1:5", 1, "udpin:127.0.0.1:5", False), ("udpin:127.0.0.1:5", None, "udpin:127.0.0.1:50", False),
    ("udpin:127.0.0.1:5", None, "udpin:0.0.0.0:5", False), ("udpin:127.0.0.1:5", None, "/dev/ttyACM0", False),
    ("udpin:127.0.0.1:5", None, None, False), ("", None, "", False), ("", None, None, False)])
def test_only_the_own_link_of_a_live_program_counts_as_simulator(url, code, other, expected):
    """A real vehicle must never be treated as the simulator: that would drop its hardware parameters."""
    s = sim.Simulator()
    s.url, s.proc = url, Proc()
    s.proc.code = code
    assert s.linked(other) is expected


def test_start_returns_before_the_work(env):
    s = sim.Simulator()
    s.progress, s.error = 0.7, "old"
    s.start(None, None, None, env.connect)
    assert (s.phase, s.progress, s.error, s.busy, len(env.jobs), env.procs) == ("starting", 0.0, "", True, 1, [])
    assert s.status()["vehicle"] == "copter" and s.status()["model"] == "x"


def test_successful_start(env):
    s = running(env)
    assert env.links == [s.url] == ["udpin:127.0.0.1:40000"] and s.linked(s.url) and s.status()["running"]
    assert env.procs[0].args[0].endswith("copter")


@pytest.mark.parametrize("state", ["starting", "running"])
def test_second_start_is_refused_and_changes_nothing(env, state):
    s = sim.Simulator()
    s.start(None, None, None, env.connect)
    if state == "running":
        env.run()
    before = (s.phase, s.plan, s.url, s._run, len(env.jobs), len(env.procs))
    with pytest.raises(sim.SimError, match="already running"):
        s.start(None, None, None, env.connect)
    assert (s.phase, s.plan, s.url, s._run, len(env.jobs), len(env.procs)) == before


def test_unsimulatable_build_leaves_the_state_alone(env, monkeypatch):
    def refuse(*a):
        raise sim.SimError("no model")
    monkeypatch.setattr(sim, "make_plan", refuse)
    s = sim.Simulator()
    with pytest.raises(sim.SimError, match="no model"):
        s.start({"frame": []}, None, None, env.connect)
    assert s.phase == "off" and s.plan is None and env.jobs == [] and s._run == 0


# ---------------------------------------------------------------- what is started
def test_process_is_detached_local_and_logs_to_the_folder(env):
    s = running(env, home=(1.0, 2.0, 3.0))
    p = env.procs[0]
    assert p.kw["cwd"] == s.folder and p.kw["stdin"] == subprocess.DEVNULL and p.kw["stderr"] == subprocess.STDOUT
    assert p.kw["close_fds"] is True and p.kw["start_new_session"] is True and "shell" not in p.kw
    assert p.args[p.args.index("--serial0") + 1] == "udpclient:127.0.0.1:40000" and p.args[p.args.index("--rc-in-port") + 1] == "40001"
    assert p.args[p.args.index("--home") + 1] == "1.0000000,2.0000000,3.0,0"
    assert p.kw["stdout"].closed                                    # the handle of the parent is not left open


def test_default_home(env):
    running(env)
    args = env.procs[0].args
    assert args[args.index("--home") + 1] == "39.9250180,32.8369560,938.0,0"


def test_windows_start_without_a_console_window(env, monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    monkeypatch.setattr(sim.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    running(env)
    assert env.procs[0].kw["creationflags"] == 0x08000000 and "start_new_session" not in env.procs[0].kw
    assert env.jobs_made == [77] and env.jobs_closed == []             # tied to this program: it cannot be left over


def test_no_job_object_outside_windows(env):
    running(env).stop()
    assert env.jobs_made == [] and env.jobs_closed == []


@pytest.mark.parametrize("vehicle,model,slot", [("copter", "x", "copter-x"), ("copter", "+", "copter-plus"), ("copter", "octa-quad", "copter-octa-quad"),
                                                ("plane", "quadplane-tri", "plane-quadplane-tri"), ("copter", "../x:y", "copter-___x_y")])
def test_one_folder_per_vehicle_inside_the_data_folder(env, vehicle, model, slot):
    s, plan = sim.Simulator(), sim.Plan()
    plan.vehicle, plan.model = vehicle, model
    s._launch(Path("p"), plan, [], sim.HOME, False)
    assert s.folder == sim.data_dir() / "vehicles" / slot and s.folder.is_dir()


def test_files_written_for_the_program(env):
    s, plan = sim.Simulator(), sim.Plan()
    plan.defaults = {"FRAME_CLASS": 2, "RC3_TRIM": 1100, "Q_X": 0.5}
    plan.physics = {"mass": 1.5}
    s._launch(Path("p"), plan, [{"name": "../../evil.lua", "content": "-- \u00e7"}, {"name": "mix.lua", "content": "ok"}], sim.HOME, False)
    lines = (s.folder / "defaults.parm").read_text(encoding="utf-8").splitlines()
    assert "FRAME_CLASS 2" in lines and "RC3_TRIM 1100" in lines and "Q_X 0.5" in lines and "INS_ACCSCAL_X 1.001" in lines
    assert len([ln for ln in lines if ln.startswith("RC3_TRIM")]) == 1              # the plan overrides the calibration
    assert json.loads((s.folder / "airframe.json").read_text(encoding="utf-8")) == {"mass": 1.5}
    assert sorted(p.name for p in (s.folder / "scripts").iterdir()) == ["evil.lua", "mix.lua"]
    assert (s.folder / "scripts" / "evil.lua").read_text(encoding="utf-8") == "-- \u00e7"
    assert not (sim.data_dir() / "evil.lua").exists()


@pytest.mark.parametrize("fresh", [False, True])
def test_parameters_are_erased_only_on_request(env, fresh):
    s = running(env)
    s.stop()
    (s.folder / "eeprom.bin").write_bytes(b"saved")
    (s.folder / "logs").mkdir()
    s.start(None, None, None, env.connect, fresh=fresh)
    env.run()
    assert (s.folder / "eeprom.bin").exists() is not fresh and (s.folder / "logs").is_dir() and s.phase == "running"


def test_fresh_start_without_saved_parameters(env):
    assert running(env, fresh=True).phase == "running"


def test_lua_files_of_the_build_are_passed_on(env, monkeypatch):
    plan = sim.Plan()
    monkeypatch.setattr(sim, "make_plan", lambda *a: (plan, {"files": [{"name": "frame.lua", "content": "x"}]}))
    s = running(env)
    assert (s.folder / "scripts" / "frame.lua").read_text(encoding="utf-8") == "x"


# ---------------------------------------------------------------- failures
@pytest.mark.parametrize("error,text", [(RuntimeError("no heartbeat"), "no heartbeat"), (OSError(98, "Address already in use"), "already in use"),
                                        (TimeoutError("timed out"), "timed out")])
def test_failed_link_kills_the_program(env, error, text):
    def connect(url):
        raise error
    s = sim.Simulator()
    s.start(None, None, None, connect)
    env.run()
    assert s.phase == "failed" and text in s.error and "(" not in s.error.replace(str(error), "") and s.url == "" and s.proc is None
    assert env.procs[0].calls[0] == "terminate" and env.procs[0].code is not None
    s.start(None, None, None, env.connect)                         # a failed start can be repeated
    env.run()
    assert s.phase == "running" and s.error == ""


def test_program_that_crashed_is_reported_with_its_last_line(env):
    env.output = b"starting\nPANIC: bad model\n\n"

    def connect(url):
        env.procs[0].code = -11
        raise RuntimeError("no heartbeat")
    s = sim.Simulator()
    s.start(None, None, None, connect)
    env.run()
    assert s.error == "no heartbeat (PANIC: bad model)" and env.procs[0].calls == []      # nothing to kill


@pytest.mark.parametrize("error", [FileNotFoundError("gone"), PermissionError("not executable"), OSError(8, "Exec format error")])
def test_program_that_cannot_be_executed(env, monkeypatch, error):
    def popen(*a, **k):
        raise error
    monkeypatch.setattr(sim.subprocess, "Popen", popen)
    s = sim.Simulator()
    s.start(None, None, None, env.connect)
    env.run()
    assert s.phase == "failed" and str(error) in s.error and s.url == "" and not env.links and not s.busy


def test_failed_download(env, monkeypatch):
    monkeypatch.setattr(sim, "find_program", lambda v: None)

    def download(vehicle, progress):
        raise sim.SimError("offline")
    monkeypatch.setattr(sim, "download", download)
    s = sim.Simulator()
    s.start(None, None, None, env.connect)
    env.run()
    assert (s.phase, s.error, env.procs, env.links) == ("failed", "offline", [], [])


def test_download_then_start_with_progress(env, monkeypatch, tmp_path):
    seen = []
    s = sim.Simulator()

    def download(vehicle, progress):
        progress(0.5, 1)
        seen.append((vehicle, s.phase, s.progress, s.status()["progress"]))
        return tmp_path / "downloaded"
    monkeypatch.setattr(sim, "find_program", lambda v: None)
    monkeypatch.setattr(sim, "download", download)
    s.start(None, None, None, env.connect)
    env.run()
    assert seen == [("copter", "downloading", 0.5, 0.5)] and s.phase == "running" and env.procs[0].args[0] == str(tmp_path / "downloaded")


# ---------------------------------------------------------------- stop and cancel
def test_stop_terminates_and_forgets_the_link(env):
    s = running(env)
    s.stop()
    assert env.procs[0].calls == ["terminate", ("wait", 3)] and (s.phase, s.error, s.url, s.proc) == ("off", "", "", None)
    s.stop()                                                        # twice is harmless
    assert s.phase == "off" and len(env.procs[0].calls) == 2


def test_program_that_ignores_terminate_is_killed(env):
    s = running(env)
    env.procs[0].stubborn = True
    s.stop()
    assert env.procs[0].calls == ["terminate", ("wait", 3), "kill", ("wait", 3)] and not s.running


def test_ended_program_is_not_signalled_again(env):
    s = running(env)
    env.procs[0].code = 1
    s.stop()
    assert env.procs[0].calls == [] and s.proc is None


def test_windows_stop_ends_the_whole_process_tree(env, monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    monkeypatch.setattr(sim.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    ran = []
    monkeypatch.setattr(sim.subprocess, "run", lambda args, **kw: ran.append(args))
    s = running(env)
    s.stop()
    assert ran == [["taskkill", "/PID", "4321", "/T", "/F"]] and "terminate" not in env.procs[0].calls
    assert env.jobs_closed == ["job"] and s._job is None


def test_stop_before_the_work_starts_nothing(env):
    s = sim.Simulator()
    s.start(None, None, None, env.connect)
    s.stop()
    env.run()
    assert (s.phase, env.procs, env.links) == ("off", [], [])


def test_stop_while_the_program_is_looked_for(env, monkeypatch):
    s = sim.Simulator()

    def find(vehicle):
        s.stop()

    def download(vehicle, progress):
        progress(0.1, 1)
    monkeypatch.setattr(sim, "find_program", find)
    monkeypatch.setattr(sim, "download", download)
    s.start(None, None, None, env.connect)
    env.run()
    assert s.phase == "off" and not s.busy


def test_stop_during_the_download_cancels_it(env, monkeypatch):
    s, after = sim.Simulator(), []

    def download(vehicle, progress):
        s.stop()
        progress(0.3, 1)
        after.append("continued")
    monkeypatch.setattr(sim, "find_program", lambda v: None)
    monkeypatch.setattr(sim, "download", download)
    s.start(None, None, None, env.connect)
    env.run()
    assert after == [] and (s.phase, s.error, env.procs, env.links) == ("off", "", [], [])


@pytest.mark.parametrize("fails", [False, True])
def test_stop_while_connecting_stays_off(env, fails):
    s = sim.Simulator()

    def connect(url):
        s.stop()
        if fails:
            raise RuntimeError("closed")
    s.start(None, None, None, connect)
    env.run()
    assert (s.phase, s.error, s.running) == ("off", "", False) and env.procs[0].code is not None


def test_old_job_cannot_touch_a_newer_start(env):
    s = sim.Simulator()
    s.start(None, None, None, env.connect)
    s.stop()
    s.start(None, None, None, env.connect)
    env.run()                                                       # the cancelled one
    assert env.procs == [] and s.phase == "starting"
    env.run()
    assert s.phase == "running" and len(env.procs) == 1


def test_late_failure_of_a_stopped_run_does_not_touch_the_next_one(env):
    """stop() ends the waiting connection; its thread reports that after the next run has begun."""
    s = sim.Simulator()

    def stopped_meanwhile(url):
        s.stop()
        s.start(None, None, None, env.connect)
        env.run()
        raise RuntimeError("closed")
    s.start(None, None, None, stopped_meanwhile)
    env.run()
    assert s.status()["phase"] == "running" and s.status()["error"] == "" and s.running and env.procs[1].poll() is None


# ---------------------------------------------------------------- the program dies later
@pytest.mark.parametrize("log,error", [(b"a\nSegmentation fault\n", "The simulator has ended (Segmentation fault)"), (b"", "The simulator has ended"), (b"  \n\n", "The simulator has ended")])
def test_crash_after_the_start_is_shown(env, log, error):
    env.output = log
    s = running(env)
    env.procs[0].code = 139
    st = s.status()
    assert (st["phase"], st["error"], st["running"]) == ("failed", error, False) and not s.linked(s.url)
    s.start(None, None, None, env.connect)
    env.run()
    assert s.status()["phase"] == "running" and len(env.procs) == 2


def test_status_message_follows_the_language(env):
    s = running(env)
    env.procs[0].code = 1
    token = LANG.set("tr")
    try:
        error = s.status()["error"]
    finally:
        LANG.reset(token)
    assert error and error != "The simulator has ended"


def test_last_words_are_limited_and_tolerate_binary_output(env):
    env.output = b"\xff\xfe\n" + b"x" * 500
    s = running(env)
    assert s.last_words() == "x" * 200
    (s.folder / "simulator.log").unlink()
    assert s.last_words() == ""


def test_notes_are_a_copy(env):
    s = running(env)
    s.plan.notes.append("note")
    s.status()["notes"].append("other")
    assert s.plan.notes == ["note"]


def test_free_port_is_taken_on_this_computer_only(monkeypatch):
    bound = []

    class Sock:
        def __init__(self, family, kind):
            bound.append((family, kind))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            bound.append("closed")

        def bind(self, address):
            bound.append(address)

        def getsockname(self):
            return ("127.0.0.1", 45678)
    monkeypatch.setattr(sim.socket, "socket", Sock)
    assert sim._free_port() == 45678
    assert bound == [(sim.socket.AF_INET, sim.socket.SOCK_DGRAM), ("127.0.0.1", 0), "closed"]
