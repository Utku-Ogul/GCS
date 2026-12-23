"""app/telemetry.py: recorder, recording files and the .tlog index.

Format: unsigned 64-bit big-endian microseconds since 1970, then the raw MAVLink packet (the same as Mission Planner and MAVProxy).
"""
import errno
import os
import queue
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st
from pymavlink.dialects.v10 import ardupilotmega as v1
from pymavlink.dialects.v20 import ardupilotmega as v2

from app import telemetry
from app.platform_files import is_private
from app.settings import SETTINGS
from app.telemetry import Recorder, TlogError, file_path, files, index

T0 = 1_700_000_000_000_000
GB = 1024 ** 3


def packer(mod=v2, system=1, component=1):
    return mod.MAVLink(None, srcSystem=system, srcComponent=component)


def heartbeat(mod=v2, system=1, component=1, autopilot=3, armed=False):
    m = mod.MAVLink_heartbeat_message(2, autopilot, 128 if armed else 0, 5, 3, 3)
    return bytes(m.pack(packer(mod, system, component)))


def hud(alt, mod=v2, system=1):
    return bytes(mod.MAVLink_vfr_hud_message(1.5, 2.5, 10, 20, alt, 0.5).pack(packer(mod, system)))


def signed(alt):
    mav = packer()
    mav.signing.secret_key, mav.signing.sign_outgoing, mav.signing.timestamp = b"k" * 32, True, 1000
    return bytes(v2.MAVLink_vfr_hud_message(1.5, 2.5, 10, 20, alt, 0.5).pack(mav))


def rec(t_s, packet):
    return struct.pack(">Q", T0 + round(t_s * 1e6)) + packet


def times(data):
    return [round(r[0], 6) for r in index(data)]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(telemetry, "TLOG_DIR", tmp_path / "t" / "telemetry")
    monkeypatch.setattr(telemetry.shutil, "disk_usage", lambda p: SimpleNamespace(free=100 * GB))
    return tmp_path / "t" / "telemetry"


@pytest.fixture
def recorder():
    r = Recorder()
    yield r
    r.stop()


# ================================================================= recorder
def test_new_recorder_is_idle(recorder, folder):
    assert recorder.status() == {"on": False, "file": None, "error": None, "lost": 0}
    recorder.put(b"nothing is open")
    recorder.stop()
    assert not folder.exists()


def test_records_are_written_in_order_with_the_time_in_microseconds(recorder, folder, monkeypatch):
    clock = iter([1_700_000_000.0, 1_700_000_000.25, 1_700_000_001.5])
    packets = [heartbeat(), hud(1), signed(2)]
    recorder.start()
    monkeypatch.setattr(telemetry, "time", SimpleNamespace(time=lambda: next(clock), monotonic=time.monotonic, strftime=time.strftime))
    for p in packets:
        recorder.put(p)
    name = recorder.name
    recorder.stop()
    want = b"".join(rec(t, p) for t, p in zip((0, 0.25, 1.5), packets))
    assert (folder / name).read_bytes() == want
    assert recorder.status() == {"on": False, "file": name, "error": None, "lost": 0}


def test_written_file_can_be_indexed(recorder, folder):
    recorder.start()
    for i in range(50):
        recorder.put(hud(i))
    recorder.stop()
    idx = index((folder / recorder.name).read_bytes())
    assert len(idx) == 50 and {r[3] for r in idx} == {v2.MAVLINK_MSG_ID_VFR_HUD}


def test_name_is_accepted_by_the_file_list_and_private(recorder, folder):
    recorder.start()
    assert recorder.status()["on"] is True
    assert file_path(recorder.name) == folder / recorder.name
    assert is_private(folder / recorder.name) and is_private(folder)


def test_two_connections_in_one_second_never_overwrite(recorder, folder, monkeypatch):
    monkeypatch.setattr(telemetry.time, "strftime", lambda f: "20260101-120000")
    names = []
    for i in range(3):
        recorder.start()
        recorder.put(hud(i))
        names.append(recorder.name)
    recorder.stop()
    assert names == [f"20260101-120000_{n}.tlog" for n in (1, 2, 3)]
    for i, n in enumerate(names):
        assert (folder / n).read_bytes()[8:] == hud(i)


def test_no_free_name_is_an_error_and_does_not_touch_the_files(recorder, folder, monkeypatch):
    def taken(*a):
        raise FileExistsError(errno.EEXIST, "exists")
    monkeypatch.setattr(telemetry.platform_files, "create_private", taken)
    recorder.start()
    assert recorder.status() == {"on": False, "file": None, "error": "no free file name", "lost": 0}


@pytest.mark.parametrize("err", [errno.EACCES, errno.EROFS, errno.ENOSPC, errno.EMFILE])
def test_file_cannot_be_created(recorder, monkeypatch, err):
    def fail(*a):
        raise OSError(err, os.strerror(err))
    monkeypatch.setattr(telemetry.platform_files, "create_private", fail)
    recorder.start()
    s = recorder.status()
    assert s["on"] is False and s["file"] is None and os.strerror(err) in s["error"]
    recorder.put(b"dropped silently")                 # must not disturb the link
    assert recorder.status() == s


def test_folder_is_blocked_by_a_file(recorder, folder):
    folder.parent.mkdir()
    folder.write_text("not a folder", encoding="utf-8")
    recorder.start()
    assert recorder.status()["on"] is False and recorder.error
    assert folder.read_text(encoding="utf-8") == "not a folder"


def test_switched_off_creates_nothing(recorder, folder):
    SETTINGS.force(record_telemetry=False)
    recorder.start()
    recorder.put(hud(1))
    assert recorder.status()["on"] is False and not folder.exists()


def test_switched_off_during_the_connection_stops_writing(recorder, folder):
    recorder.start()
    recorder.put(hud(1))
    SETTINGS.force(record_telemetry=False)
    recorder.put(hud(2))
    recorder.stop()
    assert (folder / recorder.name).read_bytes()[8:] == hud(1)


def test_error_of_the_last_connection_is_cleared_on_start(recorder):
    recorder.error, recorder.lost, recorder.name = "disk", 7, "old.tlog"
    recorder.start()
    s = recorder.status()
    assert s["on"] and s["error"] is None and s["lost"] == 0 and s["file"] != "old.tlog"


@pytest.mark.parametrize("free,ok", [(200 * 1024 ** 2, True), (200 * 1024 ** 2 - 1, False), (0, False), (GB, True)])
def test_stops_before_the_disk_is_full(recorder, monkeypatch, free, ok):
    monkeypatch.setattr(telemetry.shutil, "disk_usage", lambda p: SimpleNamespace(free=free))
    monkeypatch.setattr(telemetry, "time", SimpleNamespace(time=time.time, monotonic=lambda: 5000.0, strftime=time.strftime))
    recorder.start()
    recorder.put(hud(1))
    if ok:
        recorder.stop()
        assert recorder.error is None
    else:
        recorder._thread.join(2)
        assert recorder.status()["on"] is False and "full" in recorder.error
        recorder.put(hud(2))
        recorder.stop()
        assert "full" in recorder.error                # still shown after the disconnection


def test_disk_is_checked_again_every_ten_seconds(recorder, monkeypatch):
    now, asked = [1000.0], []

    def usage(p):
        asked.append(now[0])
        return SimpleNamespace(free=GB)
    monkeypatch.setattr(telemetry.shutil, "disk_usage", usage)
    monkeypatch.setattr(telemetry, "time", SimpleNamespace(time=time.time, monotonic=lambda: now[0], strftime=time.strftime))
    q = queue.Queue()
    recorder._file = SimpleNamespace(write=lambda b: now.__setitem__(0, struct.unpack(">d", b)[0]), flush=lambda: None, close=lambda: None)
    for t in (1000.0, 1005.0, 1010.0, 1010.5, 1020.0, 1021.0):
        q.put(struct.pack(">d", t))
    q.put(None)
    recorder._run(q, recorder._file)
    assert asked == [1000.0, 1010.5, 1021.0]


class BadFile:
    def __init__(self, fail_on, err=errno.ENOSPC, close_fails=False):
        self.fail_on, self.err, self.close_fails, self.closed, self.data = fail_on, err, close_fails, 0, []

    def write(self, b):
        self.data.append(b)
        if self.fail_on == "write" and len(self.data) == 2:
            raise OSError(self.err, os.strerror(self.err))

    def flush(self):
        if self.fail_on == "flush":
            raise OSError(self.err, os.strerror(self.err))

    def close(self):
        self.closed += 1
        if self.close_fails:
            raise OSError(self.err, os.strerror(self.err))


@pytest.mark.parametrize("where", ["write", "flush"])
@pytest.mark.parametrize("close_fails", [False, True])
@pytest.mark.parametrize("err", [errno.ENOSPC, errno.EIO, errno.EDQUOT])
def test_write_error_ends_the_recording_only(recorder, where, close_fails, err):
    f = recorder._file = BadFile(where, err, close_fails)
    q = recorder._q = queue.Queue()
    for b in (b"a", b"b", b"c"):
        q.put(b)
    if where == "flush":
        q.get(); q.get()                               # flushing happens when nothing is waiting
    recorder._run(q, f)                                # returns, does not raise
    s = recorder.status()
    assert s["on"] is False and os.strerror(err) in s["error"] and f.closed == 1
    left = q.qsize()
    recorder.put(b"after the error")
    assert q.qsize() == left


def test_flushes_when_idle_so_a_crash_loses_little(recorder):
    flushed = []
    f = recorder._file = BadFile(None)
    f.flush = lambda: flushed.append(len(f.data))
    q = queue.Queue()
    for b in (b"a", b"b", b"c"):
        q.put(b)

    def get(real=q.get):
        return real() if not q.empty() else None
    q.get = get
    recorder._run(q, f)
    assert f.data == [b"a", b"b", b"c"] and flushed == [3]


def test_error_on_the_final_close_is_reported(recorder):
    f = recorder._file = BadFile(None, close_fails=True)
    q = queue.Queue()
    q.put(None)
    recorder._run(q, f)
    recorder.stop()
    assert os.strerror(errno.ENOSPC) in recorder.error and recorder.status()["on"] is False


def test_full_queue_counts_losses_and_never_blocks(recorder):
    recorder._file, recorder._q = BadFile(None), queue.Queue(maxsize=2)
    t = time.monotonic()
    for i in range(5):
        recorder.put(hud(i))
    assert recorder.status()["lost"] == 3 and time.monotonic() - t < 1
    kept = [recorder._q.get_nowait()[8:] for _i in range(2)]
    assert kept == [hud(0), hud(1)]


def test_stop_with_a_stuck_writer_still_ends_it(recorder, monkeypatch):
    f = recorder._file = BadFile(None)
    q = recorder._q = queue.Queue(maxsize=2)
    q.put(b"a"); q.put(b"b")
    real_put = q.put
    monkeypatch.setattr(q, "put", lambda item, block=True, timeout=None: real_put(item, block=False))      # no waiting in a test
    joined = []
    recorder._thread = SimpleNamespace(join=lambda timeout: joined.append(timeout))
    recorder.stop()
    assert joined and joined[0] <= 5 and recorder.status()["on"] is False and recorder.lost == 1
    assert f.closed == 0                               # closing would wait for the stalled write
    recorder._run(q, f)                                # the disk answers again: the writer comes to its end
    assert f.data == [b"b"] and f.closed == 1


def test_stop_twice(recorder, folder):
    recorder.start()
    recorder.put(hud(1))
    recorder.stop()
    before = (folder / recorder.name).read_bytes()
    recorder.stop()
    assert (folder / recorder.name).read_bytes() == before and recorder.error is None


def test_stalled_writer_does_not_write_into_the_next_recording(recorder, folder, monkeypatch):
    go, busy, real_open = threading.Event(), threading.Event(), os.fdopen

    def opened(fd, mode):
        f = real_open(fd, mode)

        def slow(b):
            busy.set()
            go.wait(5)
            f.write(b)
        return SimpleNamespace(write=slow, flush=f.flush, close=f.close)
    monkeypatch.setattr(telemetry.os, "fdopen", opened)
    recorder.start()
    monkeypatch.setattr(telemetry.os, "fdopen", real_open)
    old, old_name = recorder._thread, recorder.name
    recorder.put(hud(1)); recorder.put(hud(2))
    assert busy.wait(5)
    recorder._thread = SimpleNamespace(join=lambda timeout: None)          # the two seconds pass, the writer is still busy
    recorder.stop()
    recorder.start()
    go.set()
    old.join(5)
    recorder.put(hud(3))
    recorder.stop()
    for name, want in ((recorder.name, [hud(3)]), (old_name, [hud(1), hud(2)])):
        data = (folder / name).read_bytes()
        assert [data[r[1]:r[1] + r[2]] for r in index(data)] == want
    assert recorder.error is None


def test_concurrent_senders_keep_records_whole(recorder, folder):
    recorder.start()
    ts = [threading.Thread(target=lambda n=n: [recorder.put(hud(n * 100 + i)) for i in range(100)]) for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    recorder.stop()
    data = (folder / recorder.name).read_bytes()
    assert sorted(data[r[1]:r[1] + r[2]] for r in index(data)) == sorted(hud(i) for i in range(400))
    assert len(data) == sum(8 + r[2] for r in index(data)) and recorder.lost == 0


# ================================================================= files
def test_no_folder_no_files():
    assert files() == []


def test_file_list_newest_first_without_foreign_files(folder):
    folder.mkdir(parents=True)
    for i, n in enumerate(["b.tlog", "a.tlog", "c.tlog"]):
        (folder / n).write_bytes(b"x" * (i + 1))
        os.utime(folder / n, (1000 + i, 1000 + i))
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    (folder / ".hidden.tlog").write_text("x", encoding="utf-8")
    (folder / "x.tlog.bak").write_text("x", encoding="utf-8")
    (folder / "dir.tlog").mkdir()
    assert files() == [{"name": "c.tlog", "size": 3, "mtime": 1002}, {"name": "a.tlog", "size": 2, "mtime": 1001},
                       {"name": "b.tlog", "size": 1, "mtime": 1000}]


@pytest.mark.parametrize("name", [
    "", ".tlog", "..", "../secret.tlog", "..\\secret.tlog", "/etc/passwd", "a/b.tlog", "a\\b.tlog", ".hidden.tlog", "-rf.tlog", "a.tlog/",
    "a.tlog\0", "a\0.tlog", "a.TLOG", "a.bin", "a", "a.tlog.txt", "%2e%2e.tlog", "a:b.tlog", "\u00fc.tlog", "a\n.tlog", " a.tlog", "~.tlog",
    "x" * 82 + ".tlog", "a*.tlog", "$HOME.tlog"])
def test_bad_names_are_refused(folder, name):
    folder.mkdir(parents=True)
    (folder.parent / "secret.tlog").write_text("secret", encoding="utf-8")
    with pytest.raises(TlogError) as e:
        file_path(name)
    assert e.value.code == 422


@pytest.mark.parametrize("name", ["a.tlog", "2026-01-01 12-00-00.tlog", "flight_1+2.tlog", "a..b.tlog", "x" * 81 + ".tlog"])
def test_good_names(folder, name):
    folder.mkdir(parents=True)
    with pytest.raises(TlogError) as e:
        file_path(name)
    assert e.value.code == 404
    (folder / name).write_bytes(b"")
    assert file_path(name) == folder / name


def link(p, target):
    try:
        p.symlink_to(target)
    except OSError:                                    # Windows without developer mode
        pytest.skip("symbolic links are not allowed here")


def test_links_are_not_listed(folder):
    folder.mkdir(parents=True)
    (folder / "a.tlog").write_bytes(b"x")
    link(folder / "link.tlog", folder / "a.tlog")
    link(folder / "broken.tlog", folder / "missing")
    assert [f["name"] for f in files()] == ["a.tlog"]


def test_file_deleted_while_listing(folder, monkeypatch):
    folder.mkdir(parents=True)
    for n in ("a.tlog", "b.tlog"):
        (folder / n).write_bytes(b"x")
    real = Path.is_file

    def is_file(p):
        found = real(p)
        if p.name == "a.tlog":
            p.unlink()
        return found
    monkeypatch.setattr(Path, "is_file", is_file)
    assert [f["name"] for f in files()] == ["b.tlog"]


@pytest.mark.parametrize("make", [lambda p, f: p.mkdir(), lambda p, f: link(p, f), lambda p, f: link(p, f.parent / "nowhere")])
def test_only_regular_files_are_opened(folder, make):
    folder.mkdir(parents=True)
    (folder.parent / "secret").write_text("s", encoding="utf-8")
    make(folder / "a.tlog", folder.parent / "secret")
    with pytest.raises(TlogError) as e:
        file_path("a.tlog")
    assert e.value.code == 404


def test_trailing_newline_never_opens_a_file(folder):
    folder.mkdir(parents=True)
    (folder / "a.tlog").write_bytes(b"x")
    with pytest.raises(TlogError):
        file_path("a.tlog\n")


# ================================================================= index
@pytest.mark.parametrize("packet,msg_id,system", [
    (heartbeat(), 0, 1), (heartbeat(v1, 7), 0, 7), (heartbeat(system=255), 0, 255), (hud(5), 74, 1), (hud(5, v1, 3), 74, 3), (signed(5), 74, 1)])
def test_index_of_one_packet(packet, msg_id, system):
    assert index(rec(0, packet)) == [(0.0, 8, len(packet), msg_id, system)]


def test_signed_packet_has_13_more_bytes_and_the_next_one_is_found():
    assert len(signed(5)) == len(hud(5)) + 13
    data = rec(0, signed(5)) + rec(1, hud(6)) + rec(2, hud(7, v1))
    assert times(data) == [0, 1, 2]


def test_message_id_above_255():
    p = bytes(v2.MAVLink_open_drone_id_basic_id_message(1, 1, bytes(20), 1, 1, b"A" * 20).pack(packer()))
    assert index(rec(0, p))[0][3] == v2.MAVLINK_MSG_ID_OPEN_DRONE_ID_BASIC_ID == 12900


@pytest.mark.parametrize("data", [b"", b"\0", bytes(8), bytes(15), bytes(16), bytes(1000), b"\xfd" * 500, b"\xfe" * 500, b"text " * 99])
def test_no_packets(data):
    assert index(data) == []


@pytest.mark.parametrize("packet", [heartbeat(), heartbeat(v1), signed(3)])
def test_every_truncation_drops_only_the_last_record(packet):
    whole = rec(0, hud(1)) + rec(1, hud(2))
    last = rec(2, packet)
    for cut in range(len(last)):
        assert times(whole + last[:cut]) == [0, 1]
    assert times(whole + last) == [0, 1, 2]


@pytest.mark.parametrize("packet", [hud(300), hud(300, v1)])
def test_one_wrong_bit_anywhere_in_a_packet_drops_it(packet):
    for i in range(len(packet)):
        bad = bytearray(packet)
        bad[i] ^= 0x10
        assert times(rec(0, hud(1)) + rec(1, bytes(bad)) + rec(2, hud(2))) == [0, 2], i


@pytest.mark.parametrize("junk", [b"\0", b"\xfd", b"\xfe\x00", b"\xfd" * 40, b"noise" * 100, bytes(5000)])
def test_garbage_between_records_is_skipped(junk):
    data = rec(0, hud(1)) + junk + rec(1, hud(2)) + junk + rec(2, hud(3))
    assert times(data) == [0, 1, 2]
    assert [data[r[1]:r[1] + r[2]] for r in index(data)] == [hud(1), hud(2), hud(3)]


def test_unknown_message_is_skipped():
    unknown = bytearray(hud(1))
    unknown[7:10] = (60000).to_bytes(3, "little")
    assert 60000 not in v2.mavlink_map
    assert times(rec(0, hud(1)) + rec(1, bytes(unknown)) + rec(2, hud(2))) == [0, 2]


@pytest.mark.parametrize("junk,found", [(100_000, 1), (100_001, 0)])
def test_gives_up_on_a_file_without_telemetry(junk, found):
    assert len(index(bytes(junk) + rec(0, hud(1)))) == found


def test_long_damage_after_a_good_record_is_survived():
    assert times(rec(0, hud(1)) + bytes(150_000) + rec(1, hud(2))) == [0, 1]


@pytest.mark.parametrize("at,want", [
    ([0, 1, 2], [0, 1, 2]), ([0, 0, 0], [0, 0, 0]), ([5, 3, 4, 6], [0, 0, 1, 3]), ([10, 9, 8], [0, 0, 0]),
    ([0, 0.000001], [0, 0.000001]), ([0, 60], [0, 60]),
    ([0, 1, 3600 * 72, 3600 * 72 + 1], [0, 1, 61, 62]), ([0, 1, 10 ** 9, 2, 3], [0, 1, 61, 61, 62])])          # the clock was set; one damaged time stamp
def test_time_never_runs_backwards(at, want):
    assert times(b"".join(rec(t, hud(i)) for i, t in enumerate(at))) == want


def test_time_starts_at_the_first_whole_packet():
    assert times(rec(0, hud(1))[:-1] + rec(7, hud(2)) + rec(8, hud(3))) == [0, 1]


@pytest.mark.parametrize("usec", [0, 2 ** 64 - 1])
def test_extreme_timestamps(usec):
    assert index(struct.pack(">Q", usec) + hud(1))[0][0] == 0


def test_twenty_thousand_records():
    one = b"".join(rec(i / 100, hud(i)) for i in range(20_000))
    idx = index(one)
    assert len(idx) == 20_000 and idx[-1][0] == pytest.approx(199.99, abs=1e-6)


@settings(max_examples=60, deadline=None)
@given(st.binary(max_size=600))
def test_random_bytes_never_break_the_index(data):
    for t, ofs, size, _id, _sys in index(data):
        assert t >= 0 and 8 <= ofs and ofs + size <= len(data)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(st.binary(max_size=12).filter(lambda b: 0xFD not in b and 0xFE not in b), st.integers(0, 1000)), min_size=1, max_size=12))
def test_all_good_packets_survive_random_garbage(parts):
    data = b"".join(j + rec(i, hud(a)) for i, (j, a) in enumerate(parts))
    idx = index(data)
    assert [data[r[1]:r[1] + r[2]] for r in idx] == [hud(a) for _j, a in parts]
    assert [round(r[0]) for r in idx] == list(range(len(parts)))
