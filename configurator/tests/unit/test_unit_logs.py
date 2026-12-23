"""app/logs.py: list, download and erase of DataFlash logs, with virtual time and a simulated ArduPilot log server.

Behaviour of the vehicle side: ArduPilot libraries/AP_Logger/AP_Logger_MAVLinkLogTransfer.cpp. A failed read is answered with
count=0, a short read with the real count; both end the stream. Everything is ignored while armed.
"""
import errno
import os
import time as real_time
from types import SimpleNamespace

import pytest
from pymavlink.dialects.v20 import ardupilotmega as m

from app import logs as logs_mod
from app.logs import Logs, VehicleError
from app.vehicle import VEHICLE
from fakes import fake_vehicle
from test_unit_telemetry_recording import link

ID = 7


def blob(n):
    return bytes((i * 7 + i // 256) % 255 + 1 for i in range(n))              # no zero byte: a hole is always visible


def entry(i, size, num=1, last=None, utc=1_700_000_000):
    return m.MAVLink_log_entry_message(i, num, last if last is not None else i, utc, size)


def chunk(data, ofs, log=ID, count=None):
    part = data[ofs:ofs + 90]
    n = len(part) if count is None else count
    return m.MAVLink_log_data_message(log, ofs, n, list(part[:n]) + [0] * (90 - len(part[:n])))


class Runaway(BaseException):
    """The virtual time limit is over."""


class World:
    """Virtual clock, vehicle and log server in one. `change(chunks, nth)` alters the answer to the nth data request."""

    def __init__(self, monkeypatch, tmp_path):
        self.t, self.limit, self.events = 1000.0, 3600.0, []
        self.sent, self.stored, self.change, self.requests = [], {}, lambda c, n: c, []
        self.answer_list = lambda n: [entry(i, len(d), len(self.stored)) for i, d in self.stored.items()] or [entry(0, 0, 0)]
        self.lists = 0
        self.wall = 1_700_000_000.0
        monkeypatch.setattr(VEHICLE, "hooks", [])
        monkeypatch.setattr(VEHICLE, "before_close", [])
        self.logs = Logs(VEHICLE)
        monkeypatch.setattr(logs_mod, "time", SimpleNamespace(
            monotonic=lambda: self.t, sleep=self.sleep, time=lambda: self.wall, strftime=lambda f: "20260101-120000"))
        monkeypatch.setattr(logs_mod, "start_thread", lambda fn, *a: fn(*a))
        monkeypatch.setattr(logs_mod, "LOG_DIR", tmp_path / "logs")
        monkeypatch.setattr(logs_mod, "summarize", lambda p: {"ok": True})
        monkeypatch.setattr(VEHICLE, "_wait", self.wait)
        self.dir = tmp_path / "logs"

    def sleep(self, s):
        self.t += s
        if self.t > 1000 + self.limit:
            raise Runaway
        for ev in [e for e in self.events if e[0] <= self.t - 1000]:
            self.events.remove(ev)
            ev[1]()

    def wait(self, pred, timeout):
        if not pred():
            self.sleep(timeout)
        return pred()

    def at(self, t, fn):
        self.events.append((t, fn))

    def feed(self, msgs):
        for x in msgs:
            self.logs.handle(x)

    # vehicle side: every *_send of the MAVLink object
    def __getattr__(self, name):
        if not name.endswith("_send"):
            raise AttributeError(name)

        def send(*a):
            self.sent.append((name[:-5], a))
            if name == "log_request_list_send":
                self.lists += 1
                self.feed(self.answer_list(self.lists))
            elif name == "log_request_data_send":
                self.requests.append(a[3:5])
                data = self.stored[a[2]]
                chunks = [chunk(data, o, a[2]) for o in range(a[3], min(len(data), a[3] + a[4]), 90)]
                self.feed(self.change(chunks, len(self.requests)))
            elif name == "log_erase_send":
                self.stored.clear()
        return send

    def names(self):
        return [n for n, _a in self.sent]

    def download(self, data=None, log=ID, size=None):
        if data is not None:
            self.stored[log] = data
        self.logs.entries = {log: {"id": log, "size": len(self.stored[log]) if size is None else size}}
        self.logs._listed = (VEHICLE.conn, VEHICLE.target_system)
        try:
            return self.logs.start_download(log)
        except Runaway:
            pytest.fail("the download never ends")

    def saved(self, job):
        return (self.dir / job.file).read_bytes()


@pytest.fixture
def w(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    with fake_vehicle():
        VEHICLE.conn.mav = world
        yield world


# ================================================================= list
def test_list_is_sorted_and_the_transfer_is_closed(w):
    w.answer_list = lambda n: [entry(3, 30, 3, 3), entry(1, 10, 3, 3), entry(2, 20, 3, 3, utc=0)]
    out = w.logs.list()
    assert [(e["id"], e["size"], e["time_utc"], e["last_log_num"]) for e in out] == [
        (1, 10, 1_700_000_000, 3), (2, 20, 0, 3), (3, 30, 1_700_000_000, 3)]
    assert w.sent[0] == ("log_request_list", (1, VEHICLE.target_component, 0, 0xFFFF)) and w.names() == ["log_request_list", "log_request_end"]


def test_list_with_log_id_zero(w):
    """common.xml: LOG_ENTRY messages can start with id 1 or 0."""
    w.answer_list = lambda n: [entry(0, 10, 2, 1), entry(1, 20, 2, 1)]
    assert [e["id"] for e in w.logs.list()] == [0, 1]


def test_an_empty_log_and_a_gap_do_not_delay_the_list(w):
    """The vehicle reports both with size 0; the list waited 12 s for them every time."""
    w.answer_list = lambda n: [entry(1, 10, 4, 4), entry(2, 0, 4, 4), entry(3, 0, 4, 4, utc=0), entry(4, 40, 4, 4)]
    t = w.t
    assert [e["id"] for e in w.logs.list()] == [1, 4] and w.t - t < 0.5 and w.lists == 1
    with pytest.raises(VehicleError, match="not in the list"):
        w.logs.start_download(2)


def test_no_logs(w):
    assert w.logs.list() == [] and w.lists == 1


@pytest.mark.parametrize("silent,ok", [(0, True), (1, True), (2, True), (3, False)])
def test_silent_vehicle_is_asked_three_times(w, silent, ok):
    w.answer_list = lambda n: [entry(1, 10)] if n > silent else []
    if ok:
        assert [e["id"] for e in w.logs.list()] == [1] and w.lists == silent + 1
    else:
        with pytest.raises(VehicleError):
            w.logs.list()
        assert w.lists == 3
    assert w.logs._lock.acquire(blocking=False)                # free for the next attempt
    w.logs._lock.release()


def test_lost_entry_is_asked_for_again(w):
    w.answer_list = lambda n: [entry(1, 10, 3), entry(3, 30, 3)] + ([entry(2, 20, 3)] if n > 1 else [])
    assert [e["id"] for e in w.logs.list()] == [1, 2, 3] and w.lists == 2


def test_lost_entry_that_never_comes_shows_the_rest(w):
    w.answer_list = lambda n: [entry(1, 10, 3), entry(3, 30, 3)]
    assert [e["id"] for e in w.logs.list()] == [1, 3] and w.lists == 3


def test_duplicate_entries_are_one_log(w):
    w.answer_list = lambda n: [entry(1, 10, 2), entry(1, 11, 2), entry(2, 5, 2)]
    assert [(e["id"], e["size"]) for e in w.logs.list()] == [(1, 11), (2, 5)]


def test_old_list_is_forgotten(w):
    w.stored = {1: b"x", 2: b"y"}
    w.logs.list()
    w.stored = {5: b"z"}
    assert [e["id"] for e in w.logs.list()] == [5] and 1 not in w.logs.entries


def test_empty_log_is_not_offered(w):
    w.answer_list = lambda n: [entry(1, 0, 2), entry(2, 50, 2)]
    assert [e["id"] for e in w.logs.list()] == [2]
    with pytest.raises(VehicleError):
        w.logs.start_download(1)
    assert "log_request_data" not in w.names()


# ================================================================= refusals: nothing may be sent
@pytest.mark.parametrize("what", ["list", "download", "erase"])
@pytest.mark.parametrize("why", ["armed", "silent", "no link"])
def test_refused_without_sending(w, what, why, monkeypatch):
    w.logs.entries, w.logs._listed = {ID: {"id": ID, "size": 100}}, (VEHICLE.conn, VEHICLE.target_system)
    if why == "armed":
        VEHICLE.armed = True
    elif why == "silent":
        VEHICLE.last_heartbeat = real_time.monotonic() - 6
    else:
        VEHICLE.conn = None
    fn = {"list": w.logs.list, "download": lambda: w.logs.start_download(ID), "erase": w.logs.erase_all}[what]
    with pytest.raises(VehicleError):
        fn()
    assert w.sent == [] and w.logs.jobs == {} and ID in w.logs.entries


@pytest.mark.parametrize("what", ["list", "erase"])
def test_refused_during_a_download(w, what):
    w.logs._dl = {"id": 1}
    with pytest.raises(VehicleError):
        (w.logs.list if what == "list" else w.logs.erase_all)()
    assert w.sent == []


def test_second_download_is_refused(w):
    refused = []

    def second():
        with pytest.raises(VehicleError):
            w.logs.start_download(ID)
        refused.append(len(w.requests))
    w.at(0.25, second)
    w.change = lambda c, n: c[:3] if n == 1 else c
    job = w.download(blob(1000))
    assert refused == [1] and job.state == "done" and len(w.logs.jobs) == 1


@pytest.mark.parametrize("delta,ok", [(0, True), (1, False)])
def test_size_limit(w, monkeypatch, delta, ok):
    monkeypatch.setattr(logs_mod, "MAX_LOG_BYTES", 900)
    if ok:
        assert w.download(blob(900)).state == "done"
    else:
        with pytest.raises(VehicleError):
            w.download(blob(900 + delta))
        assert w.sent == []


def test_default_limit_is_two_gigabytes(w):
    w.stored[ID] = b"x"
    with pytest.raises(VehicleError):
        w.download(size=2 * 1024 ** 3 + 1)
    assert w.sent == []


@pytest.mark.parametrize("log", [99, -1, 0])
def test_unknown_id(w, log):
    w.stored = {ID: b"x" * 10}
    w.logs.list()                                              # leaves the internal marker -1 behind
    w.sent.clear()
    with pytest.raises((VehicleError, KeyError)):              # KeyError: the marker itself (the API only takes 0..65535)
        w.logs.start_download(log)
    assert w.sent == []


def test_list_of_another_vehicle_is_not_used(w):
    w.stored = {ID: blob(500)}
    w.logs.list()
    conn = VEHICLE.conn
    VEHICLE.reset_state()                                      # what connect() does
    VEHICLE.conn, VEHICLE.target_system, VEHICLE.last_heartbeat = conn, 2, real_time.monotonic() + 3600
    with pytest.raises(VehicleError, match="not in the list"):
        w.logs.start_download(ID)


# ================================================================= download
@pytest.mark.parametrize("size", [1, 2, 89, 90, 91, 179, 180, 181, 4096, 90 * 700 + 13])
def test_every_size_arrives_exactly(w, size):
    data = blob(size)
    job = w.download(data)
    assert (job.state, job.error, job.done, job.total) == ("done", None, size, size)
    assert w.saved(job) == data and "notes" not in job.summary and job.file == f"20260101-120000_log{ID}.bin"
    assert w.requests == [(0, 0xFFFFFFFF)] and w.names()[-1] == "log_request_end"
    assert w.logs._dl is None and logs_mod.platform_files.is_private(w.dir / job.file)


@pytest.mark.parametrize("change", [
    lambda c, n: c[::-1], lambda c, n: c + c, lambda c, n: [x for y in c for x in (y, y)], lambda c, n: c[5:] + c[:5]],
    ids=["reversed", "twice", "each twice", "rotated"])
def test_order_and_duplicates_do_not_matter(w, change):
    data = blob(2000)
    w.change = change
    job = w.download(data)
    assert w.saved(job) == data and len(w.requests) == 1


def test_first_copy_wins_over_a_different_duplicate(w):
    data = blob(270)
    w.change = lambda c, n: c + [chunk(b"\xee" * 270, 90)]
    assert w.saved(w.download(data)) == data


@pytest.mark.parametrize("lost,first_request", [
    ([0], (0, 90)), ([90], (90, 90)), ([1980], (1980, 90)), ([90, 180, 270], (90, 270)), ([90, 270], (90, 90)), ([0, 900], (0, 90)),
    (list(range(0, 2000, 90)), (0, 2070)), (list(range(0, 2000, 180)), (0, 90))])
def test_only_the_first_gap_is_requested_again(w, lost, first_request):
    data = blob(2000)
    w.change = lambda c, n: [x for x in c if n > 1 or x.ofs not in lost]
    job = w.download(data)
    assert job.state == "done" and w.saved(job) == data and w.requests[1] == first_request
    gaps = [o for o in lost if o - 90 not in lost]
    assert len(w.requests) == 1 + len(gaps)


def test_large_gap_is_requested_in_parts(w):
    data = blob(90 * 2000)
    w.change = lambda c, n: [] if n == 1 else c
    job = w.download(data)
    assert w.saved(job) == data
    assert w.requests[1][0] == 0 and all(65536 <= r[1] <= 65536 + 180 for r in w.requests[1:-1])
    assert [r[0] for r in w.requests[1:]] == [sum(r[1] for r in w.requests[1:i]) for i in range(1, len(w.requests))]


def test_no_new_request_while_data_flows(w):
    data = blob(900)
    parts = [chunk(data, o) for o in range(0, 900, 90)]
    w.change = lambda c, n: []
    for i, p in enumerate(parts):
        w.at(0.9 * (i + 1), lambda p=p: w.feed([p]))
    job = w.download(data)
    assert w.requests == [(0, 0xFFFFFFFF)] and w.saved(job) == data


def test_lossy_link_still_gives_an_exact_file(w):
    import random
    rnd, data = random.Random(1), blob(30_000)
    w.change = lambda c, n: [x for x in c if rnd.random() > 0.3]
    assert w.saved(w.download(data)) == data


def test_foreign_chunks_are_ignored(w):
    data = blob(500)
    other = b"\xee" * 1000
    w.change = lambda c, n: [chunk(other, 0, log=ID + 1), chunk(other, 90, log=0)] + c + [chunk(other, 540), chunk(other, 900)]
    job = w.download(data)
    assert w.saved(job) == data and job.done == 500


def test_chunk_longer_than_the_rest_does_not_grow_the_file(w):
    data = blob(500)
    w.change = lambda c, n: [chunk(data + b"\xee" * 90, 450)] + c[:-1]
    assert w.saved(w.download(data)) == data


def test_count_above_90_is_limited(w):
    data = blob(270)

    def change(c, n):
        c[0].count = 255
        return c
    w.change = change
    assert w.saved(w.download(data)) == data


def test_chunks_without_a_download_are_ignored(w):
    w.feed([chunk(blob(90), 0)])
    assert w.logs._dl is None and w.logs.entries == {}


@pytest.mark.parametrize("count", [0, 1, 40, 89])
def test_short_chunk_in_the_middle_is_requested_again(w, count):
    data = blob(900)
    w.change = lambda c, n: c[:3] + [chunk(data, 270, count=count)] if n == 1 else c
    job = w.download(data)
    assert job.state == "done" and w.saved(job) == data


@pytest.mark.parametrize("real,listed", [(450, 900), (500, 900), (899, 900), (100, 5000)])
def test_log_that_is_shorter_than_listed(w, real, listed):
    """common.xml: LOG_ENTRY.size "may be approximate"; ArduPilot answers past the end with count=0."""
    data = blob(real)
    w.stored[ID] = data
    w.change = lambda c, n: c + ([chunk(data, w.requests[-1][0] if not c else real, count=0)] if len(data) % 90 == 0 else [])
    job = w.download(size=listed)
    assert job.state == "done" and w.saved(job) == data and str(real) in job.summary["notes"][0] and str(listed) in job.summary["notes"][0]


def test_short_log_without_a_summary_still_says_so(w, monkeypatch):
    monkeypatch.setattr(logs_mod, "summarize", lambda p: (_ for _ in ()).throw(ValueError("corrupt")))
    w.stored[ID] = blob(100)
    job = w.download(size=900)
    assert "corrupt" in job.summary["error"] and "100" in job.summary["error"] and "900" in job.summary["error"]


def test_card_error_with_later_data_is_not_the_end_of_the_log(w):
    data = blob(900)
    w.change = lambda c, n: [chunk(data, 270, count=0) if x.ofs == 270 else x for x in c]
    job = w.download(data)
    assert job.state == "failed" and w.logs.files() == []


def test_vehicle_without_any_data_is_a_failure(w):
    data = blob(900)
    w.change = lambda c, n: [chunk(data, 0, count=0)]
    assert w.download(data).state == "failed"


def test_log_messages_without_a_link_are_ignored(w):
    VEHICLE.conn = None
    w.feed([entry(1, 10)])
    assert w.logs.entries == {}


def test_unaligned_chunk_does_not_count_as_a_missing_one(w):
    data = blob(900)
    w.change = lambda c, n: [x for x in c if x.ofs != 450] + [chunk(data, 45)] if n == 1 else c
    job = w.download(data)
    assert job.state == "done" and w.saved(job) == data


# ================================================================= end of a download that cannot succeed
def test_vehicle_that_never_answers(w):
    w.change = lambda c, n: []
    job = w.download(blob(900))
    assert job.state == "failed" and "10" in job.error and job.file is None and w.logs.files() == []
    assert 30 <= w.t - 1000 <= 120 and w.names()[-1] == "log_request_end" and w.logs._dl is None


def test_block_that_never_arrives_ends_the_download(w):
    w.change = lambda c, n: [x for x in c if x.ofs != 450]
    job = w.download(blob(900))
    assert job.state == "failed" and w.logs.files() == []


@pytest.mark.parametrize("event,state", [("arm", "failed"), ("silent", "failed"), ("unplug", "failed"), ("cancel", "cancelled")])
def test_stopped_half_way(w, event, state):
    def happen():
        if event == "arm":
            VEHICLE.armed = True
        elif event == "silent":
            VEHICLE.last_heartbeat = real_time.monotonic() - 6
        elif event == "unplug":
            VEHICLE.conn = None
        else:
            w.logs.cancel()
    w.change = lambda c, n: c[:3]
    w.at(0.5, happen)
    job = w.download(blob(9000))
    assert job.state == state and job.file is None and w.logs.files() == [] and w.t - 1000 <= 1
    assert bool(job.error) is (state == "failed")
    assert w.logs._dl is None and len(w.requests) == 1
    if event != "unplug":
        assert w.names()[-1] == "log_request_end"
    late = chunk(blob(9000), 900)
    w.feed([late])                                             # a late chunk must not raise or start anything
    assert w.logs._dl is None


# ---- a transfer that goes on in the vehicle: it answers nothing else meanwhile and refuses to arm ("Downloading logs")
def late(w, n=1, step=0.1, log=ID):
    before = w.names().count("log_request_end")
    for _i in range(n):
        w.t += step
        w.feed([chunk(blob(900), 0, log)])
    return w.names().count("log_request_end") - before


@pytest.mark.parametrize("event", ["arm", "silent", "cancel"])
def test_vehicle_that_goes_on_sending_is_told_to_stop_again(w, event):
    test_stopped_half_way(w, event, "cancelled" if event == "cancel" else "failed")
    VEHICLE.armed, VEHICLE.last_heartbeat = False, real_time.monotonic()
    assert late(w) >= 0
    assert late(w, 30) in (2, 3)                              # about once per second, not for every packet
    w.t += 6                                                  # it has stopped; what comes now was asked for by another station
    assert late(w, 30) == 0


def test_after_reconnecting_the_old_transfer_is_ended(w):
    w.change = lambda c, n: c[:3]
    w.at(0.5, lambda: setattr(VEHICLE, "conn", None))
    link_, sys_ = VEHICLE.conn, VEHICLE.target_system
    assert w.download(blob(9000)).state == "failed"
    w.t += 60
    VEHICLE.conn = link_
    w.sent.clear()
    assert late(w) == 1 and w.sent[0] == ("log_request_end", (sys_, VEHICLE.target_component))


def test_download_of_another_station_is_left_alone(w):
    assert late(w, 20) == 0
    assert w.download(blob(900)).state == "done" and late(w, 20) == 0
    w.logs._left = VEHICLE.target_system + 1
    assert late(w, 20) == 0


def test_old_transfer_is_ended_while_the_next_one_waits(w):
    w.change = lambda c, n: c[:3]
    w.at(0.5, w.logs.cancel)
    w.download(blob(9000))
    w.change = lambda c, n: [chunk(blob(9000), 0, ID + 1)] if n == 2 else c
    w.logs._ended = 0.0
    before = len(w.sent)
    assert w.download(blob(900)).state == "done"
    assert "log_request_end" in [n for n, _a in w.sent[before:before + 3]]


def test_closing_the_link_ends_the_transfer_first(w):
    w.logs.leave()
    assert w.sent == []                                       # nothing is running
    w.change = lambda c, n: c[:3]
    w.at(0.5, lambda: [hook() for hook in VEHICLE.before_close])
    assert w.download(blob(9000)).state == "cancelled" and w.names()[-2:] == ["log_request_end"] * 2


def test_list_ends_a_transfer_that_is_in_the_way(w):
    """Started before a restart of this program: nobody here knows of it, the vehicle just does not answer."""
    w.answer_list = lambda n: [entry(1, 10)] if "log_request_end" in w.names() else []
    assert [e["id"] for e in w.logs.list()] == [1] and w.names()[:3] == ["log_request_list", "log_request_end", "log_request_list"]


def test_cancel_wins_over_completion_and_does_not_block_the_next_one(w):
    w.change = lambda c, n: w.logs.cancel() or c
    assert w.download(blob(900)).state == "cancelled"
    w.change = lambda c, n: c
    w.logs.cancel()                                            # nothing is running: must not cancel the next download
    assert w.download(blob(900)).state == "done"


def test_send_error_fails_the_job(w):
    def broken(c, n):
        raise OSError(errno.EIO, "serial port gone")
    w.change = broken
    job = w.download(blob(900))
    assert job.state == "failed" and "serial port gone" in job.error and w.logs._dl is None
    w.change = lambda c, n: c
    assert w.download(blob(900)).state == "done"


def test_folder_cannot_be_created(w):
    w.dir.write_text("a file", encoding="utf-8")
    job = w.download(blob(900))
    assert job.state == "failed" and job.file is None and job.error


def test_disk_full_leaves_no_partial_log(w, monkeypatch):
    real = os.fdopen

    class Half:
        def __init__(self, fd, mode):
            self.f = real(fd, mode)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def write(self, data):
            self.f.write(data[:len(data) // 2])
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    monkeypatch.setattr(logs_mod.platform_files.os, "fdopen", Half)
    job = w.download(blob(900))
    assert job.state == "failed" and os.strerror(errno.ENOSPC) in job.error
    assert w.logs.files() == [] and list(w.dir.iterdir()) == []


def test_unreadable_log_is_kept_without_a_summary(w, monkeypatch):
    def bad(p):
        raise ValueError("corrupt")
    monkeypatch.setattr(logs_mod, "summarize", bad)
    job = w.download(blob(900))
    assert job.state == "done" and "corrupt" in job.summary["error"] and w.saved(job) == blob(900)


def test_time_left_follows_the_present_speed(w):
    """90 % arrive at once, the gaps come slowly: with the average the page said "1 s left" for 20 minutes."""
    data, seen = blob(90 * 1000), []
    w.change = lambda c, n: c[:900] if n == 1 else c[:1]
    for t in range(1, 40):
        w.at(t, lambda: seen.append(next(iter(w.logs.jobs.values())).as_dict()))
    job = w.download(data)
    late = seen[-1]
    assert (late["total"] - late["done"]) / late["rate"] > 5 and late["rate"] < late["done"] / 40
    assert job.rate == pytest.approx(len(data) / (w.t - 1000), rel=0.1), "at the end the average, for the next estimate"


def test_progress_and_rate(w):
    data, seen = blob(900), []
    w.change = lambda c, n: c[:5] if n == 1 else c
    w.at(0.5, lambda: seen.append(next(iter(w.logs.jobs.values())).as_dict()))
    job = w.download(data)
    assert seen[0]["state"] == "running" and seen[0]["done"] == 450 and seen[0]["rate"] == pytest.approx(450 / 0.25)
    assert job.as_dict()["done"] == 900 and job.as_dict()["total"] == 900


def test_as_dict_is_a_copy(w):
    job = w.download(blob(10))
    job.as_dict()["state"] = "x"
    assert job.state == "done"


def test_old_jobs_are_forgotten_after_an_hour(w):
    a = w.download(blob(10)); a.started = w.wall - 3599
    b = w.download(blob(10)); b.started = w.wall - 3601
    c = w.download(blob(10))
    assert set(w.logs.jobs) == {a.id, c.id}


# ================================================================= erase
@pytest.mark.parametrize("disarmed,left,result", [(1, 1, 0), (0, 1, 1), (None, 1, 1), (1, 2, 2)])
def test_a_vehicle_that_logs_while_disarmed_starts_a_new_log(w, disarmed, left, result):
    if disarmed is not None:
        VEHICLE.params["LOG_DISARMED"] = float(disarmed)
    w.answer_list = lambda n: [entry(i, 4096, left, left) for i in range(1, left + 1)]
    assert w.logs.erase_all() == result


def test_erase_sends_once_and_reads_back(w):
    w.stored = {1: b"x", 2: b"y"}
    assert w.logs.erase_all() == 0
    assert w.names() == ["log_erase", "log_request_list", "log_request_end"]
    assert w.sent[0][1] == (1, VEHICLE.target_component)


def test_erase_that_did_not_work_is_visible(w):
    w.answer_list = lambda n: [entry(1, 10, 2), entry(2, 10, 2)]
    assert w.logs.erase_all() == 2


def test_erase_unverified_is_an_error(w):
    w.answer_list = lambda n: []
    with pytest.raises(VehicleError):
        w.logs.erase_all()
    assert w.names().count("log_erase") == 1


# ================================================================= stored files
def test_files(w):
    assert w.logs.files() == []
    w.dir.mkdir()
    good = ["20260101-120000_log1.bin", "20260102-120000_log65535.bin"]
    for n in good + ["x.bin", "20260101-120000_log1.bin.part", "20260101-120000_log123456.bin", "telemetry"]:
        (w.dir / n).write_bytes(b"abc")
    out = w.logs.files()
    assert [f["name"] for f in out] == good[::-1] and {f["size"] for f in out} == {3} and out[0]["mtime"] > 0


@pytest.mark.parametrize("name", ["", "..", "../20260101-120000_log1.bin", "/20260101-120000_log1.bin", "20260101-120000_log1.bin/..",
                                  "20260101-120000_log1.BIN", "20260101-120000_log.bin", "x20260101-120000_log1.bin", "20260101-120000_log1.bin\0",
                                  "٢0260101-120000_log1.bin", "20260101-120000_log1.bin\n", "20260101-120000_log9.bin"])
def test_file_path_refuses(w, name):
    w.dir.mkdir()
    (w.dir / "20260101-120000_log1.bin").write_bytes(b"x")
    with pytest.raises(VehicleError):
        w.logs.file_path(name)


def test_file_path(w):
    w.dir.mkdir()
    p = w.dir / "20260101-120000_log1.bin"
    p.write_bytes(b"x")
    assert w.logs.file_path(p.name) == p
    (w.dir / "20260101-120000_log2.bin").mkdir()
    with pytest.raises(VehicleError):
        w.logs.file_path("20260101-120000_log2.bin")


def test_dangling_link_does_not_break_the_list(w):
    w.dir.mkdir()
    (w.dir / "20260101-120000_log1.bin").write_bytes(b"x")
    link(w.dir / "20260101-120000_log2.bin", w.dir / "gone")
    assert [f["name"] for f in w.logs.files()] == ["20260101-120000_log1.bin"]


def test_link_out_of_the_folder_is_refused(w):
    w.dir.mkdir()
    (w.dir.parent / "secret").write_text("s", encoding="utf-8")
    link(w.dir / "20260101-120000_log1.bin", w.dir.parent / "secret")
    with pytest.raises(VehicleError):
        w.logs.file_path("20260101-120000_log1.bin")
