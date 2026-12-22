"""Linux and Windows behave differently here. The Windows branches are also exercised on Linux as far as they can be simulated;
the tests marked `on_windows` / `on_linux` need the real system call and run in the CI job of that system."""
import ast
import errno
import mimetypes
import os
import re
import socket
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import link, main, platform_files as pf, telemetry
from app.main import app
from app.observers import DOOR
from platform_checks import assert_private

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
H = {"X-GCS-Request": "1"}
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
on_windows = pytest.mark.skipif(not pf.WINDOWS, reason="needs the real Windows API; runs in the Windows CI job")
on_linux = pytest.mark.skipif(pf.WINDOWS, reason="file mode bits do not exist on Windows")


# ------------------------------------------------------------------ places
def test_places_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert pf.config_dir(False, {}) == tmp_path / ".config" / "gcs-configurator"
    assert pf.data_dir(False, {}, packaged=False) == ROOT                 # started from source: as before
    assert pf.data_dir(False, {}, packaged=True) == tmp_path / ".local" / "share" / "gcs-configurator"
    assert pf.data_dir(False, {"XDG_DATA_HOME": "relative"}, packaged=True) == tmp_path / ".local" / "share" / "gcs-configurator"


def test_places_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    env = {"LOCALAPPDATA": str(tmp_path / "L"), "APPDATA": str(tmp_path / "R")}
    assert pf.config_dir(True, env) == tmp_path / "L" / "gcs-configurator"      # not the roaming profile
    assert pf.data_dir(True, env, packaged=True) == tmp_path / "L" / "gcs-configurator"
    assert pf.data_dir(True, env, packaged=False) == ROOT
    assert pf.config_dir(True, {}) == tmp_path / "AppData" / "Local" / "gcs-configurator"


@pytest.mark.parametrize("windows", [False, True])
def test_data_folder_can_be_chosen(windows, tmp_path):
    assert pf.data_dir(windows, {"GCS_DATA_DIR": str(tmp_path)}, packaged=True) == tmp_path


# ------------------------------------------------------------------ private files (both systems)
def test_private_files_and_folders(tmp_path):
    f = tmp_path / "a" / "b" / "secret.json"
    pf.write_private(f, "é\n")
    assert f.read_bytes() == "é\n".encode()                                # UTF-8, no conversion of line ends
    for p in (f, f.parent, f.parent.parent):
        assert_private(p)
    pf.write_private(f, b"two")
    assert f.read_bytes() == b"two" and [p.name for p in f.parent.iterdir()] == ["secret.json"]
    assert_private(f)
    with pytest.raises(FileExistsError):
        pf.create_private(f)


def test_open_existing_file_becomes_private_when_rewritten(tmp_path):
    f = tmp_path / "old.json"
    f.write_text("{}", encoding="utf-8")
    if not pf.WINDOWS:
        f.chmod(0o644)
        assert not pf.is_private(f)
    pf.write_private(f, "{}")
    assert_private(f)


def test_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "keys.json"
    pf.write_private(f, "old")

    def refuse(*_a):
        raise PermissionError(errno.EACCES, "in use")
    monkeypatch.setattr(pf.os, "replace", refuse)
    monkeypatch.setattr(pf.time, "sleep", lambda _s: None)
    with pytest.raises(PermissionError):
        pf.write_private(f, "new")
    assert f.read_text(encoding="utf-8") == "old" and [p.name for p in tmp_path.iterdir()] == ["keys.json"]


@on_linux
def test_leftover_link_is_not_followed(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("x", encoding="utf-8")
    (tmp_path / "keys.json.tmp").symlink_to(victim)
    pf.write_private(tmp_path / "keys.json", "secret")
    assert victim.read_text(encoding="utf-8") == "x"


@on_windows
def test_access_list_as_seen_by_windows_itself(tmp_path):
    """Read back with PowerShell, independent of our own reading code."""
    f = tmp_path / "x" / "keys.json"
    pf.write_private(f, "{}")
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-Acl -LiteralPath $env:GCS_T).Access | % { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value }"],
                       # without PSModulePath: started from PowerShell 7, version 5.1 would load the modules of version 7
                       env={**{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}, "GCS_T": str(f)}, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert set(r.stdout.split()) == {pf._win_user_sid(), "S-1-5-18", "S-1-5-32-544"}, r.stderr
    plain = tmp_path / "plain"
    plain.write_text("", encoding="utf-8")
    subprocess.run(["icacls", str(plain), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)       # Everyone may read
    assert not pf.is_private(plain)


# ------------------------------------------------------------------ private files (Windows logic, simulated)
def test_access_list_text():
    assert pf.private_sddl(SID, False) == f"D:P(A;;FA;;;{SID})(A;;FA;;;SY)(A;;FA;;;BA)"
    assert pf.private_sddl(SID, True) == f"D:P(A;OICI;FA;;;{SID})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"


@pytest.mark.parametrize("sddl,ok", [
    (f"D:P(A;;FA;;;{SID})(A;;FA;;;SY)(A;;FA;;;BA)", True),
    (f"D:PAI(A;;FA;;;SY)(A;;FA;;;{SID})", True),
    (f"D:AI(A;ID;FA;;;SY)(A;ID;FA;;;{SID})", True),                          # inherited from a private folder
    (f"D:P(D;;FA;;;WD)(A;;FA;;;{SID})", True),                               # a denial takes rights away
    (f"D:P(A;;FA;;;{SID})(A;;FR;;;WD)", False),                              # everyone
    (f"D:P(A;;FA;;;{SID})(A;;0x1200a9;;;BU)", False),                        # users
    ("D:P(A;;FA;;;S-1-5-21-1111111111-2222222222-3333333333-1002)", False),   # another user
    ("D:NO_ACCESS_CONTROL", False), ("", False),                             # no list: open to everyone
    (f'D:P(XA;;FX;;;{SID};(@User.Title=="PM" && (Member_of {{BA}})))(A;;FA;;;WD)', False),      # not understood
])
def test_access_list_check(sddl, ok):
    assert pf.only_trusted(sddl, {SID, "SY", "BA"}) is ok


def test_unprotectable_drive_stores_no_key(tmp_path, monkeypatch):
    """What _win_create does on a FAT drive: an error, never an open key file."""
    from app import vehicle

    def refuse(path, directory):
        raise PermissionError(errno.EACCES, "this drive cannot protect files from other users", str(path))
    monkeypatch.setattr(pf, "WINDOWS", True)
    monkeypatch.setattr(pf, "_win_create", refuse)
    monkeypatch.setattr(vehicle, "SIGNING_FILE", tmp_path / "signing_keys.json")
    with pytest.raises(OSError, match="cannot protect"):
        vehicle.save_signing_keys({"1": "00" * 32})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("windows,failures,works", [(True, 3, True), (True, 99, False), (False, 1, False)])
def test_replacing_a_file_in_use_is_retried_on_windows(tmp_path, monkeypatch, windows, failures, works):
    calls, sleeps = [], []

    def busy(*a):
        calls.append(a)
        if len(calls) <= failures:
            raise PermissionError(errno.EACCES, "used by another process")
    monkeypatch.setattr(pf, "WINDOWS", windows)
    monkeypatch.setattr(pf.time, "sleep", sleeps.append)
    if works:
        pf._patiently(busy, 1, 2)
        assert len(calls) == failures + 1
    else:
        with pytest.raises(PermissionError):
            pf._patiently(busy, 1, 2)
    assert sum(sleeps) < 1 and (sleeps or not windows)


# ------------------------------------------------------------------ names
@pytest.mark.parametrize("name", ["NUL", "con", "Com1.json", "LPT9.param", "aux.tar.gz", "nul .txt", "COM\u00b9", "a:b", "x.param::$DATA",
                                  "name.", "name "])
def test_reserved_names(name):
    assert pf.reserved_name(name)


@pytest.mark.parametrize("name", ["console", "COM", "COM10", "nul_", "20260101-000000_1.tlog", "a.con", "", ".gitkeep"])
def test_normal_names(name):
    assert not pf.reserved_name(name)


@pytest.mark.parametrize("name", ["NUL", "com1", "aux.v2"])
def test_build_named_like_a_device(name, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    assert not pf.WINDOWS or pf.portable_stem(name) == name + "_"
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    assert c.put(f"/api/builds/{name}", json={"name": name}, headers=H).status_code == 200
    assert c.get("/api/builds").json() == [name] and c.get(f"/api/builds/{name}").json()["name"] == name
    assert c.delete(f"/api/builds/{name}", headers=H).status_code == 200 and c.get("/api/builds").json() == []


def test_device_names_are_changed_on_windows_only(monkeypatch):
    monkeypatch.setattr(pf, "WINDOWS", True)
    assert [pf.portable_stem(s) for s in ("NUL", "aux.v2", "Drone")] == ["NUL_", "aux.v2_", "Drone"]
    monkeypatch.setattr(pf, "WINDOWS", False)
    assert pf.portable_stem("NUL") == "NUL"


def test_backup_and_recording_requests_for_devices(tmp_path):
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    for name in ("NUL", "x.param::$DATA", "missing.param"):
        assert c.get(f"/api/vehicle/backups/{name}").status_code == 404, name
    with pytest.raises(telemetry.TlogError):
        telemetry.file_path("NUL.tlog")


# ------------------------------------------------------------------ network
class ScriptedSocket:
    """recvfrom raises or returns what the list says."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def recvfrom(self, _n):
        step = self.steps.pop(0)
        if isinstance(step, int):
            raise OSError(step, "simulated")
        return step


@pytest.fixture
def udp():
    c = link.GuardedUdp("127.0.0.1", 0)
    real = c.port
    yield c
    real.close()


def test_udp_reset_does_not_end_the_link(udp, monkeypatch):
    """Windows: 10054 / 10052 follow a packet we sent to a closed port; the next packet in the queue still arrives."""
    monkeypatch.setattr(udp, "_accept", lambda *_a: True)
    udp.port = ScriptedSocket(10054, 10052, errno.ECONNRESET, (b"\xfd123", ("127.0.0.1", 1)))
    assert udp.recv() == b"\xfd123" and udp.port.steps == []


@pytest.mark.parametrize("code", [10035, errno.EAGAIN, errno.ECONNREFUSED])
def test_udp_nothing_to_read(udp, code):
    udp.port = ScriptedSocket(code)
    assert udp.recv() == ""


def test_udp_resets_cannot_hold_the_reader(udp):
    udp.port = ScriptedSocket(*[10054] * (link.MAX_DATAGRAMS + 1))
    assert udp.recv() == "" and len(udp.port.steps) == 1


def test_udp_real_error_is_reported(udp):
    udp.port = ScriptedSocket(errno.EBADF)
    with pytest.raises(OSError):
        udp.recv()


def test_udp_to_a_closed_port(udp):
    """The real thing, on both systems: send to a port nobody listens on, then read."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    addr = s.getsockname()
    s.close()
    udp.locked, udp._last_rx = addr, udp.clock()
    for _i in range(3):
        udp.write(b"x")
        assert udp.recv() == ""


@pytest.mark.parametrize("windows,option", [(True, pf.SO_EXCLUSIVEADDRUSE), (False, socket.SO_REUSEADDR)])
def test_listening_ports_are_exclusive_on_windows(monkeypatch, windows, option):
    seen = []

    class S:
        def setsockopt(self, *a):
            seen.append(a)
    monkeypatch.setattr(pf, "WINDOWS", windows)
    pf.listen_option(S())
    assert seen == [(socket.SOL_SOCKET, option, 1)]
    assert pf.SO_EXCLUSIVEADDRUSE == ~socket.SO_REUSEADDR                    # value from winsock2.h


def test_every_listener_uses_the_option(monkeypatch):
    seen = []
    monkeypatch.setattr(pf, "listen_option", lambda s: seen.append(s.type))
    link.GuardedUdp("127.0.0.1", 0).close()
    monkeypatch.setattr(DOOR, "port", 0)
    DOOR.open()
    DOOR.close()
    assert [int(t) for t in seen] == [int(socket.SOCK_DGRAM), int(socket.SOCK_STREAM)]


@on_windows
def test_port_cannot_be_taken_over(udp):
    thief = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    with pytest.raises(OSError):
        thief.bind(udp.port.getsockname())
    thief.close()


def test_outgoing_udp_does_not_occupy_the_other_port(monkeypatch):
    monkeypatch.setattr(pf, "WINDOWS", True)
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind(("127.0.0.1", 0))
    peer.settimeout(2)
    c = link.GuardedUdp("127.0.0.1", peer.getsockname()[1], server=False)
    try:
        assert c.recv() == ""                                                # bound: reading before the first write works
        assert c.port.getsockname()[0] == "127.0.0.1" and c.port.getsockname()[1] not in (0, peer.getsockname()[1])
        c.write(b"hello")
        assert peer.recvfrom(100)[0] == b"hello"
    finally:
        c.close()
        peer.close()


def test_windows_serial_port_is_not_a_network_address(monkeypatch):
    seen = []
    monkeypatch.setattr(link.mavutil, "mavlink_connection", lambda url, **kw: seen.append((url, kw["baud"])))
    for name in ("COM3", "COM12", "/dev/ttyACM0"):
        link.open_link(name, 57600)
    assert seen == [("COM3", 57600), ("COM12", 57600), ("/dev/ttyACM0", 57600)]


# ------------------------------------------------------------------ web files
def test_scripts_keep_their_type_with_a_strange_registry():
    old = mimetypes.guess_type("a.js")[0]
    mimetypes.add_type("text/plain", ".js")
    try:
        pf.fix_mime_types()
        r = TestClient(app, base_url="http://127.0.0.1:8080").get("/util.js")
        assert r.headers["content-type"].startswith("text/javascript") and r.headers["x-content-type-options"] == "nosniff"
    finally:
        mimetypes.add_type(old, ".js")


# ------------------------------------------------------------------ the code itself
def _calls(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            yield name, isinstance(node.func, ast.Attribute), node


def test_text_files_always_name_their_encoding():
    """Without it Windows uses an old code page and mixes up every letter outside ASCII."""
    bad = []
    files = [*(ROOT / "app").rglob("*.py"), *(ROOT / "tools").glob("*.py"), *(ROOT / "tests").rglob("*.py"), *(REPO / "scripts").glob("*.py")]
    for f in files:
        for name, method, node in _calls(f):
            keys = {k.arg for k in node.keywords}
            text = name in ("read_text", "write_text") or (name == "open" and not method) or \
                (name in ("run", "Popen", "check_output") and {"text", "universal_newlines"} & keys)
            mode = node.args[1].value if name == "open" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else ""
            if text and "encoding" not in keys and "b" not in str(mode):
                bad.append(f"{f.relative_to(REPO)}:{node.lineno}")
    assert not bad


def test_private_files_are_only_written_in_one_place():
    """chmod and mode bits do nothing on Windows."""
    for f in (ROOT / "app").rglob("*.py"):
        if f.name != "platform_files.py":
            src = f.read_text(encoding="utf-8")
            assert not re.search(r"\.chmod\(|\bos\.open\(|\.write_text\(|\.write_bytes\(|SO_REUSEADDR", src), f.name


def test_windows_scripts():
    scripts = REPO / "scripts"
    ps1 = {p.stem for p in scripts.glob("*.ps1")}
    assert {"common", "setup", "test", "configurator", "router", "fetch_qgc", "install_deps", "install_qt", "build", "run", "setup_all", "package"} <= ps1
    for p in scripts.glob("*.ps1"):
        src = p.read_bytes()
        assert src.isascii(), f"{p.name}: Windows PowerShell 5.1 reads other characters with the old code page"
        for version in ("QGC_TAG", "QT_VERSION"):
            assert not re.search(rb"(?m)^\s*\$" + version.encode() + rb"\s*=\s*['\"]", src), f"{p.name}: versions belong in config/versions.env"
    assert "127.0.0.1" in (scripts / "configurator.ps1").read_text(encoding="utf-8")
    env = (REPO / "config" / "versions.env").read_text(encoding="utf-8")
    assert "QT_ARCH=linux_gcc_64" in env and "QT_ARCH_WINDOWS=win64_msvc2022_64" in env




# ------------------------------------------------------------------ serial ports, line ends, paths, files in use
def test_port_list_with_windows_names(monkeypatch):
    from types import SimpleNamespace as P

    from serial.tools import list_ports
    monkeypatch.setattr(list_ports, "comports", lambda: [
        P(device="COM10", description="USB Serial Device (COM10)", manufacturer="Microsoft", hwid="USB VID:PID=2DAE:1016", vid=0x2DAE),
        P(device="COM1", description="Communications Port (COM1)", manufacturer="(Standard port types)", hwid="ACPI\\PNP0501\\1", vid=None),
        P(device="COM3", description="Silicon Labs CP210x USB to UART Bridge (COM3)", manufacturer="Silicon Labs", hwid="USB", vid=0x10C4),
        P(device="COM9", description="n/a", manufacturer=None, hwid="n/a", vid=None)])
    r = TestClient(app, base_url="http://127.0.0.1:8080").get("/api/vehicle/ports").json()
    assert [(p["device"], p["hint"]) for p in r] == [("COM3", "telemetry"), ("COM1", ""), ("COM10", "")]


def test_missing_serial_port_is_an_error_message():
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    r = c.post("/api/vehicle/connect", json={"url": "COM250" if pf.WINDOWS else "/dev/ttyUSB250", "baud": 57600}, headers=H)
    assert 400 <= r.status_code < 500 and r.json()["detail"]


def test_parameter_files_with_windows_line_ends():
    from app import paramfile
    assert paramfile.loads("# header\r\nFRAME_CLASS,1\r\nBATT_CAPACITY 5000\r\n") == {"FRAME_CLASS": 1.0, "BATT_CAPACITY": 5000.0}
    assert "\r" not in paramfile.dumps({"FRAME_CLASS": 1.0}, "header")


def test_settings_file_with_windows_line_ends(tmp_path):
    from app.settings import Settings
    f = tmp_path / "settings.json"
    f.write_bytes(b'{\r\n "local_only": false\r\n}\r\n')
    assert Settings(f).get("local_only") is False


def test_folder_with_spaces_and_turkish_letters(tmp_path):
    folder = tmp_path / "Ground Station \u00e7\u011f\u0131\u015f\u0130"
    pf.write_private(folder / "logs" / "a b.json", "x")
    assert pf.is_private(folder / "logs" / "a b.json") and (folder / "logs" / "a b.json").read_bytes() == b"x"


@on_windows
def test_file_in_use_is_replaced_when_it_is_released(tmp_path):
    import threading
    f = tmp_path / "keys.json"
    pf.write_private(f, "old")
    reader = f.open("rb")                                                    # Windows refuses to replace a file that is open
    other = tmp_path / "other"
    other.write_bytes(b"")
    with pytest.raises(PermissionError):
        os.replace(other, f)
    threading.Timer(0.2, reader.close).start()
    pf.write_private(f, "new")
    assert f.read_bytes() == b"new"


@on_windows
def test_deleting_a_recording_another_program_reads(tmp_path):
    telemetry.TLOG_DIR.mkdir(parents=True)
    f = telemetry.TLOG_DIR / "20260101-000000_1.tlog"
    f.write_bytes(b"x")
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    with f.open("rb"):
        assert c.delete(f"/api/replay/files/{f.name}?confirm=true", headers=H).status_code == 409
    assert c.delete(f"/api/replay/files/{f.name}?confirm=true", headers=H).status_code == 200


# ------------------------------------------------------------------ package
def test_package_recipe(tmp_path, monkeypatch):
    """Name and content that the release workflow and the README rely on."""
    import tarfile
    import zipfile

    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import build_package as bp
    folder = tmp_path / "GCS-1.2.3-test"
    (folder / "_internal").mkdir(parents=True)
    (folder / "README.txt").write_bytes(b"x")
    for windows, archive in ((True, tmp_path / "a.zip"), (False, tmp_path / "a.tar.gz")):
        monkeypatch.setattr(bp, "WINDOWS", windows)
        bp.pack(folder, archive)
        if windows:
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
        else:
            with tarfile.open(archive) as t:
                names = [m.name for m in t if m.isfile()]
                assert all((m.uname, m.uid) == ("", 0) for m in t)           # nothing about the build machine
        assert names == ["GCS-1.2.3-test/README.txt"]
    src = (ROOT / "tools" / "build_package.py").read_text(encoding="utf-8")
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for name in ("windows-x64", "linux-x86_64"):
        assert name in src and name in release
    spec = (ROOT / "tools" / "gcs.spec").read_text(encoding="utf-8")
    assert "upx=False" in spec and "exclude_binaries=True" in spec           # one folder, no unpacking at every start
