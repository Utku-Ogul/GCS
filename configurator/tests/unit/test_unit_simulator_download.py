"""Getting the simulator program: folders, addresses, integrity check and download. No network."""
import hashlib
import http.client
import io
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app import simulator as sim

ELF, MZ = b"\x7fELF", b"MZ"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GCS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GCS_SITL_DIR", raising=False)
    monkeypatch.setattr(sim, "REPO", tmp_path / "repo")
    monkeypatch.setattr(sim, "WINDOWS", False)
    monkeypatch.setattr(sim.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(sim.platform, "system", lambda: "Linux")

    def offline(*_a):
        raise AssertionError("no test may use the network")
    monkeypatch.setattr(sim.urllib.request, "build_opener", offline)


# ---------------------------------------------------------------- folders
def test_data_folder_from_the_environment(tmp_path, monkeypatch):
    assert sim.data_dir() == tmp_path / "data" / "simulator"
    monkeypatch.setenv("GCS_DATA_DIR", "relative")
    assert sim.data_dir() == Path.cwd() / "relative" / "simulator"


@pytest.mark.parametrize("windows,env,expected", [
    (False, {"XDG_DATA_HOME": "/x/share"}, "/x/share/gcs-configurator"),
    (False, {"XDG_DATA_HOME": ""}, "HOME/.local/share/gcs-configurator"),
    (False, {"XDG_DATA_HOME": "relative"}, "HOME/.local/share/gcs-configurator"),
    (False, {}, "HOME/.local/share/gcs-configurator"),
    (True, {"LOCALAPPDATA": "/x/local"}, "/x/local/gcs-configurator"),
    (True, {}, "HOME/AppData/Local/gcs-configurator")])
def test_default_data_folder(windows, env, expected, monkeypatch, tmp_path):
    """The folder of the user also when started from source: a downloaded program does not belong in the repository."""
    for k in ("GCS_DATA_DIR", "XDG_DATA_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sim.platform_files, "WINDOWS", windows)
    assert sim.data_dir() == Path(expected.replace("HOME", tmp_path.as_posix())) / "simulator"


# ---------------------------------------------------------------- names and addresses
@pytest.mark.parametrize("vehicle,windows,name", [("copter", False, "arducopter"), ("plane", False, "arduplane"), ("copter", True, "ArduCopter.exe"),
                                                  ("plane", True, "ArduPlane.exe")])
def test_program_names(vehicle, windows, name, monkeypatch):
    assert sim.program_name(vehicle, windows) == name
    monkeypatch.setattr(sim, "WINDOWS", windows)
    assert sim.program_name(vehicle) == name


@pytest.mark.parametrize("vehicle", ["rover", "sub", "", "Copter", "../copter"])
@pytest.mark.parametrize("function", [sim.program_name, sim.downloads])
def test_unknown_vehicle_is_never_turned_into_a_path(function, vehicle):
    with pytest.raises(KeyError):
        function(vehicle, False)


@pytest.mark.parametrize("machine,arch", [("x86_64", "SITL_x86_64_linux_gnu"), ("AMD64", "SITL_x86_64_linux_gnu"), ("amd64", "SITL_x86_64_linux_gnu"),
                                          ("armv7l", "SITL_arm_linux_gnueabihf"), ("ARMv7L", "SITL_arm_linux_gnueabihf")])
def test_linux_address(machine, arch):
    assert sim.downloads("plane", False, machine) == [(f"https://firmware.ardupilot.org/Plane/stable/{arch}/arduplane", "arduplane")]


@pytest.mark.parametrize("machine", ["aarch64", "arm64", "riscv64", "i686", "", "ppc64le"])
def test_computers_without_a_published_program(machine, monkeypatch):
    monkeypatch.setattr(sim.platform, "machine", lambda: "")
    with pytest.raises(sim.SimError, match="setup_ardupilot.sh"):
        sim.downloads("copter", False, machine or None)


def test_mac_is_refused_although_the_processor_matches(monkeypatch):
    monkeypatch.setattr(sim.platform, "system", lambda: "Darwin")
    with pytest.raises(sim.SimError):
        sim.downloads("copter", False, "x86_64")


@pytest.mark.parametrize("vehicle,Name", [("copter", "Copter"), ("plane", "Plane")])
def test_windows_addresses_contain_every_library(vehicle, Name, monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    got = sim.downloads(vehicle)
    base = f"https://firmware.ardupilot.org/Tools/MissionPlanner/sitl/{Name}Stable/"
    assert got[0] == (f"{base}Ardu{Name}.elf", f"Ardu{Name}.exe")
    assert got[1:] == [(base + d, d) for d in sim.DLLS] and "cygwin1.dll" in sim.DLLS


# ---------------------------------------------------------------- integrity
def put(folder: Path, files: dict[str, bytes], sums=None):
    folder.mkdir(parents=True, exist_ok=True)
    for n, content in files.items():
        (folder / n).write_bytes(content)
    if sums is None:
        sums = json.dumps({n: hashlib.sha256(c).hexdigest() for n, c in files.items()})
    (folder / "sha256.json").write_text(sums, encoding="utf-8")


def downloaded():
    return sim.data_dir() / "bin" / "copter"


def test_intact_download_is_found():
    put(downloaded(), {"arducopter": ELF + b"1", "lib.dll": MZ})
    assert sim.find_program("copter") == downloaded() / "arducopter"
    assert sim.find_program("plane") is None


@pytest.mark.parametrize("break_it", [
    lambda d: (d / "arducopter").write_bytes(ELF + b"2"), lambda d: (d / "arducopter").write_bytes(b""), lambda d: (d / "lib.dll").write_bytes(b"x"),
    lambda d: (d / "lib.dll").unlink(), lambda d: (d / "arducopter").unlink(), lambda d: (d / "sha256.json").unlink(),
    lambda d: (d / "sha256.json").write_bytes(b""), lambda d: (d / "sha256.json").write_text("{}", encoding="utf-8"), lambda d: (d / "sha256.json").write_text("[]", encoding="utf-8"),
    lambda d: (d / "sha256.json").write_text('["arducopter"]', encoding="utf-8"), lambda d: (d / "sha256.json").write_text("null", encoding="utf-8"),
    lambda d: (d / "sha256.json").write_text('{"arducopter": "0"}', encoding="utf-8"), lambda d: (d / "sha256.json").write_text('{"arducopter":', encoding="utf-8"),
    lambda d: (d / "sha256.json").write_bytes(b"\xff\xfe\x00")])
def test_damaged_download_is_never_started(break_it):
    put(downloaded(), {"arducopter": ELF + b"1", "lib.dll": MZ})
    break_it(downloaded())
    assert sim.find_program("copter") is None


def test_a_folder_instead_of_the_program_is_not_a_program():
    put(downloaded(), {})
    (downloaded() / "arducopter").mkdir()
    assert sim.find_program("copter") is None


# ---------------------------------------------------------------- order of the places
def place(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "arducopter").write_bytes(ELF)
    return folder / "arducopter"


def test_order_environment_then_own_build_then_download(tmp_path, monkeypatch):
    put(downloaded(), {"arducopter": ELF})
    assert sim.find_program("copter") == downloaded() / "arducopter"
    own = place(tmp_path / "repo" / "external" / "ardupilot" / "build" / "sitl" / "bin")
    assert sim.find_program("copter") == own
    env = place(tmp_path / "env")
    monkeypatch.setenv("GCS_SITL_DIR", str(tmp_path / "env"))
    assert sim.find_program("copter") == env
    env.unlink()
    assert sim.find_program("copter") == own


def test_linux_build_of_the_repository_is_not_used_on_windows(tmp_path, monkeypatch):
    build = tmp_path / "repo" / "external" / "ardupilot" / "build" / "sitl" / "bin"
    build.mkdir(parents=True)
    (build / "ArduCopter.exe").write_bytes(MZ)
    monkeypatch.setattr(sim, "WINDOWS", True)
    assert sim.find_program("copter") is None


@pytest.mark.parametrize("name,head,ok", [("arducopter", ELF, True), ("arducopter", MZ, False), ("ArduCopter.exe", MZ, True), ("ArduCopter.exe", ELF, False),
                                          ("cygwin1.dll", MZ, True), ("cygwin1.dll", b"<!DOCTYPE", False), ("arducopter", b"", False),
                                          ("arducopter", b"\x7fEL", False), ("arducopter", b"<html>", False)])
def test_program_header(name, head, ok):
    assert sim._looks_right(name, head) is ok


# ---------------------------------------------------------------- redirects
@pytest.mark.parametrize("url", ["http://firmware.ardupilot.org/x", "https://firmware.ardupilot.org.evil.com/x", "https://evil.com/https://firmware.ardupilot.org/",
                                 "https://user@firmware.ardupilot.org/x", "ftp://firmware.ardupilot.org/x", "file:///etc/passwd", "https://ardupilot.org/x", ""])
def test_redirect_away_is_refused(url):
    with pytest.raises(sim.SimError, match="redirected"):
        sim._SameHost().redirect_request(urllib.request.Request(sim.HOST), None, 302, "", {}, url)


@pytest.mark.parametrize("code", [301, 302, 303, 307])
def test_redirect_on_the_same_host_is_followed(code):
    new = sim._SameHost().redirect_request(urllib.request.Request(sim.HOST + "a"), None, code, "", {}, sim.HOST + "b")
    assert new.full_url == sim.HOST + "b"


# ---------------------------------------------------------------- download
class Reply(io.BytesIO):
    def __init__(self, data, length="auto"):
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length": str(len(data) if length == "auto" else length)}


class Opener:
    def __init__(self, reply=lambda u: Reply((MZ if u.endswith((".elf", ".dll")) else ELF) + b"x" * 100)):
        self.reply, self.requests = reply, []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return self.reply(request.full_url)


def leftovers():
    return sorted(p.name for p in sim.data_dir().rglob("*") if p.is_file())


def test_successful_download_is_executable_and_recorded():
    opener = Opener()
    program = sim.download("plane", opener=opener)
    assert program == sim.data_dir() / "bin" / "plane" / "arduplane" and os.access(program, os.X_OK)
    assert json.loads((program.parent / "sha256.json").read_text(encoding="utf-8")) == {"arduplane": hashlib.sha256(program.read_bytes()).hexdigest()}
    assert leftovers() == ["arduplane", "sha256.json"]
    request, timeout = opener.requests[0]
    assert request.full_url.startswith("https://firmware.ardupilot.org/") and timeout and request.get_header("User-agent") == "gcs-simulator"


def test_default_opener_refuses_foreign_redirects(monkeypatch):
    built = []
    monkeypatch.setattr(sim.urllib.request, "build_opener", lambda *a: built.append(a) or Opener())
    sim.download("copter")
    assert built == [(sim._SameHost,)]


def test_windows_download_checks_every_file(monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    program = sim.download("copter", opener=Opener())
    sums = json.loads((program.parent / "sha256.json").read_text(encoding="utf-8"))
    assert set(sums) == {"ArduCopter.exe", *sim.DLLS} and sim.find_program("copter") == program
    (program.parent / "cygwin1.dll").write_bytes(MZ + b"changed")
    assert sim.find_program("copter") is None


def test_without_a_length_the_download_is_accepted():
    assert sim.download("copter", opener=Opener(lambda u: Reply(ELF + b"data", length=None))).read_bytes() == ELF + b"data"


def test_large_file_in_several_blocks_and_progress():
    data = ELF + b"z" * (200 * 1024)
    seen = []
    program = sim.download("copter", lambda done, total: seen.append((done, total)), Opener(lambda u: Reply(data)))
    assert program.read_bytes() == data and len(seen) == 4
    assert [d for d, _t in seen] == sorted(d for d, _t in seen) and seen[-1] == (1.0, 1)


def test_progress_over_many_files_stays_between_0_and_1(monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    seen = []
    sim.download("plane", lambda done, total: seen.append(done), Opener())
    assert seen == sorted(seen) and 0 < seen[0] and seen[-1] == pytest.approx(1.0)


@pytest.mark.parametrize("size,ok", [(99, True), (100, True), (101, False)])
def test_size_limit(size, ok, monkeypatch):
    monkeypatch.setattr(sim, "MAX_FILE", 100)
    opener = Opener(lambda u: Reply((ELF + b"x" * 200)[:size]))
    if ok:
        assert sim.download("copter", opener=opener).stat().st_size == size
    else:
        with pytest.raises(sim.SimError, match="larger than expected"):
            sim.download("copter", opener=opener)
        assert leftovers() == []


@pytest.mark.parametrize("reply,message", [
    (lambda u: Reply(b""), "incomplete"), (lambda u: Reply(b"", length=None), "incomplete"), (lambda u: Reply(ELF, length=10), "incomplete"),
    (lambda u: Reply(ELF + b"more", length=4), "incomplete"), (lambda u: Reply(MZ + b"x"), "not a program"), (lambda u: Reply(b"<html>404</html>"), "not a program")])
def test_bad_replies(reply, message):
    with pytest.raises(sim.SimError, match=message):
        sim.download("copter", opener=Opener(reply))
    assert leftovers() == [] and sim.find_program("copter") is None


def raising(error):
    def reply(url):
        raise error
    return reply


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), urllib.error.HTTPError("u", 404, "Not Found", {}, None), TimeoutError("timed out"),
                                   ConnectionResetError("reset"), OSError(28, "No space left on device")])
def test_network_and_disk_errors_become_a_readable_error(error):
    with pytest.raises(sim.SimError, match="could not be downloaded"):
        sim.download("copter", opener=Opener(raising(error)))
    assert leftovers() == []


class Breaks(Reply):
    def __init__(self, error):
        super().__init__(ELF + b"x" * 100, length=5000)
        self.error, self.n = error, 0

    def read(self, size=-1):
        self.n += 1
        if self.n > 1:
            raise self.error
        return super().read(size)


@pytest.mark.parametrize("length", ["many", "1.5", "12abc"])
def test_nonsense_length_is_a_readable_error(length):
    with pytest.raises(sim.SimError, match="could not be downloaded"):
        sim.download("copter", opener=Opener(lambda u: Reply(ELF + b"x", length=length)))
    assert leftovers() == []


def test_connection_lost_half_way():
    with pytest.raises(sim.SimError):
        sim.download("copter", opener=Opener(lambda u: Breaks(ConnectionResetError())))
    assert leftovers() == []


def test_chunked_transfer_broken_half_way_leaves_nothing():
    with pytest.raises(sim.SimError):
        sim.download("copter", opener=Opener(lambda u: Breaks(http.client.IncompleteRead(b""))))
    assert leftovers() == []


def test_a_failed_second_file_leaves_no_usable_program(monkeypatch):
    monkeypatch.setattr(sim, "WINDOWS", True)
    sim.download("copter", opener=Opener())

    def reply(url):
        if url.endswith(".dll"):
            raise ConnectionResetError
        return Reply(MZ + b"new version")
    with pytest.raises(sim.SimError):
        sim.download("copter", opener=Opener(reply))
    assert sim.find_program("copter") is None and not list(sim.data_dir().rglob("*.part"))     # old libraries are not mixed with a new program


def test_cancel_from_progress_removes_the_partial_file():
    def cancel(done, total):
        raise sim.SimError("Cancelled")
    with pytest.raises(sim.SimError, match="Cancelled"):
        sim.download("copter", cancel, Opener())
    assert leftovers() == []


def test_leftover_partial_file_of_a_killed_program_is_overwritten():
    folder = sim.data_dir() / "bin" / "copter"
    folder.mkdir(parents=True)
    (folder / "arducopter.part").write_bytes(b"garbage" * 1000)
    program = sim.download("copter", opener=Opener())
    assert program.read_bytes() == ELF + b"x" * 100 and leftovers() == ["arducopter", "sha256.json"]


def test_unsupported_computer_downloads_nothing(monkeypatch):
    monkeypatch.setattr(sim.platform, "machine", lambda: "aarch64")
    opener = Opener()
    with pytest.raises(sim.SimError):
        sim.download("copter", opener=opener)
    assert opener.requests == []
