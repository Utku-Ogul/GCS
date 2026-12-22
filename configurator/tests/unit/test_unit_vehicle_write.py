"""Bulk write job: order, backup, refusal, abort, and what the operator is told afterwards."""
import math
import struct
import threading

import pytest

from app import paramfile, versions, vehicle as vmod
from app.vehicle import VehicleError, WriteJob
from platform_checks import assert_private
from test_unit_vehicle_rig import F32, I8, I32, Autopilot, Conn, bench, hb  # noqa: F401

BASE = {"BATT_CAPACITY": 5000, "BATT_MONITOR": (0, I8), "FENCE_ENABLE": (0, I8), "FRAME_CLASS": (1, I8), "RTL_ALT_M": 15,
        "SERIAL1_BAUD": (57, I32), "LOG_BITMASK": (176126, I32)}


def w(name, value, bits=None):
    return {"name": name, "value": value, "bits": bits}


def run(v, *wanted):
    job = WriteJob("j", len(wanted))
    v._run_write(job, list(wanted))
    return job


def by_name(job):
    return {r["name"]: r for r in job.results}


# ------------------------------------------------------------------ normal
def test_written_same_and_missing(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    job = run(v, w("RTL_ALT_M", 30), w("BATT_CAPACITY", 5000), w("NOT_THERE", 1))
    assert (job.state, job.error, job.done) == ("done", None, 3)
    assert [(r["name"], r["status"]) for r in job.results] == [("RTL_ALT_M", "written"), ("BATT_CAPACITY", "same"),
                                                               ("NOT_THERE", "not_on_vehicle")], "in the order the caller asked"
    r = by_name(job)
    assert (r["RTL_ALT_M"]["old"], r["RTL_ALT_M"]["new"]) == (15.0, 30.0) and r["NOT_THERE"]["new"] == 1
    assert ap.writes() == [("RTL_ALT_M", 30.0)], "an equal or unknown parameter is not sent"


def test_empty_job(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    job = run(v)
    assert (job.state, job.results, job.done) == ("done", [], 0) and ap.sent == []


def test_enabling_parameters_come_first(bench):  # noqa: F811
    names = [*vmod.ENABLERS, "AAA", "ZZZ"]
    v, ap = bench.vehicle({n: 0 for n in names})
    run(v, *[w(n, 1) for n in sorted(names, reverse=True)])
    assert [n for n, _v in ap.writes()] == names


def test_parameters_that_appear_after_enabling(bench):  # noqa: F811
    """INS_HNTCH_FREQ exists only once INS_HNTCH_ENABLE is 1: the list is read again and the rest is written."""
    v, ap = bench.vehicle({"INS_HNTCH_ENABLE": (0, I8)})
    ap.reveal["INS_HNTCH_ENABLE"] = {"INS_HNTCH_FREQ": 80, "INS_HNTCH_BW": 40}
    job = run(v, w("INS_HNTCH_FREQ", 95), w("INS_HNTCH_ENABLE", 1), w("INS_HNTCH_BW", 40))
    assert ap.writes() == [("INS_HNTCH_ENABLE", 1.0), ("INS_HNTCH_FREQ", 95.0)]
    assert [r["status"] for r in job.results] == ["written", "written", "same"]
    assert len(ap.names("param_request_list_send")) == 1 and job.state == "done"


def test_still_missing_after_the_second_round_needs_a_reboot(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    job = run(v, w("CAN_D1_UC_ESC_BM", 15))
    assert job.reboot_needed is True and by_name(job)["CAN_D1_UC_ESC_BM"]["status"] == "not_on_vehicle"
    assert ap.writes() == [] and ap.names("param_request_list_send"), "the list is read again before giving up"


@pytest.mark.parametrize("name,kind", [("SERIAL1_BAUD", "copter"), ("RTL_ALT_M", "copter"), ("CAN_P1_DRIVER", "copter"), ("SERIAL1_PROTOCOL", "copter")])
def test_reboot_flag_follows_the_official_metadata(bench, name, kind):  # noqa: F811
    v, _ap = bench.vehicle({name: 0})
    job = run(v, w(name, 1))
    want = versions.describe(name, "4.7", kind)["reboot"]
    assert job.reboot_needed == want and by_name(job)[name]["reboot"] == want
    assert versions.describe("CAN_P1_DRIVER", "4.7", kind)["reboot"] and not versions.describe("RTL_ALT_M", "4.7", kind)["reboot"]


def test_unchanged_parameter_needs_no_reboot(bench):  # noqa: F811
    v, _ap = bench.vehicle({"CAN_P1_DRIVER": 1})
    assert run(v, w("CAN_P1_DRIVER", 1)).reboot_needed is False


@pytest.mark.parametrize("old,bits,want", [(0, 1, 1), (4, 1, 5), (5, 4, None), (176126, 1, 176127), (0, 0, None), (255, 256, 511)])
def test_bit_masks_keep_the_bits_of_the_vehicle(bench, old, bits, want):  # noqa: F811
    v, ap = bench.vehicle({"LOG_BITMASK": (old, I32)})
    job = run(v, w("LOG_BITMASK", 99999, bits))
    assert ap.writes() == ([] if want is None else [("LOG_BITMASK", float(want))])
    assert by_name(job)["LOG_BITMASK"]["new"] == (old if want is None else want)


def test_incomplete_list_is_read_first(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE, loaded=False)
    job = run(v, w("RTL_ALT_M", 30))
    assert job.state == "done" and [n for n, _a in ap.sent] == ["param_request_list_send", "param_set_send"]
    assert len(paramfile.loads(open(job.backup, encoding="utf-8").read())) == len(BASE), "the backup must hold the whole list"


# ------------------------------------------------------------------ backup
def test_backup_is_made_before_the_first_write(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    seen = []
    ap.on_set = lambda n, val: (seen.append([paramfile.loads(p.read_text(encoding="utf-8")) for p in vmod.BACKUP_DIR.iterdir()]), ap.store(n, val))
    job = run(v, w("RTL_ALT_M", 30))
    assert len(seen) == 1 and len(seen[0]) == 1 and seen[0][0]["RTL_ALT_M"] == 15.0
    assert paramfile.loads(open(job.backup, encoding="utf-8").read())["RTL_ALT_M"] == 15.0


def test_backup_content_and_permissions(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1, "B": 0.135, "C": -12.5, "D": (16777215, I32), "E": 1e-5})
    v.fw_version = "4.6.3"
    path = v.backup()
    assert path.parent == vmod.BACKUP_DIR and path.name.endswith("_sys1.param")
    assert_private(path)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Backup: system 1, ArduCopter 4.6.3\n")
    back = paramfile.loads(text)
    assert back.keys() == v.params.keys() and back["D"] == 16777215 and back["C"] == -12.5
    assert back["B"] == pytest.approx(0.135, rel=1e-6) and back["E"] == pytest.approx(1e-5, rel=1e-6)


def test_backup_without_version(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1})
    v.fw_version, v.vehicle_type = None, 1
    assert "ArduPlane ?" in v.backup().read_text(encoding="utf-8").splitlines()[0]


def test_two_backups_in_the_same_second(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1})
    bench.time.strftime = lambda f: "20260101-120000"
    first = v.backup()
    v.params["A"] = 2.0
    v.backup()
    assert paramfile.loads(first.read_text(encoding="utf-8"))["A"] == 1


def test_no_backup_no_write(bench, tmp_path, monkeypatch):  # noqa: F811
    """Disk full or no permission: nothing may be changed on the vehicle."""
    v, ap = bench.vehicle(BASE)
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(vmod, "BACKUP_DIR", tmp_path / "file")
    job = run(v, w("RTL_ALT_M", 30))
    assert job.state == "failed" and job.error and job.backup is None and ap.sent == []


# ------------------------------------------------------------------ refusal and abort
@pytest.mark.parametrize("armed,age", [(True, 0), (False, 5), (True, 9)])
def test_start_refused(bench, armed, age):  # noqa: F811
    v, ap = bench.vehicle(BASE, armed=armed)
    v.last_heartbeat = bench.now - age
    with pytest.raises(VehicleError):
        v.start_write([w("RTL_ALT_M", 30)])
    assert v.jobs == {} and ap.sent == [] and not vmod.BACKUP_DIR.exists()


def test_one_refused_parameter_does_not_stop_the_others(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    ap.limits["BATT_CAPACITY"] = (0, 1000)
    job = run(v, w("BATT_CAPACITY", 9000), w("RTL_ALT_M", 30))
    r = by_name(job)
    assert r["BATT_CAPACITY"]["status"] == "failed" and "returned 1000" in r["BATT_CAPACITY"]["error"]
    assert r["RTL_ALT_M"]["status"] == "written" and job.done == 2


def test_no_answer_is_reported_as_failed(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    ap.on_set = lambda n, val: None
    r = by_name(run(v, w("RTL_ALT_M", 30)))["RTL_ALT_M"]
    assert (r["status"], r["old"], r["new"]) == ("failed", 15.0, 30.0) and "no confirmation" in r["error"]


def arm_after(bench, ap, count):  # noqa: F811
    def on_set(n, val):
        ap.store(n, val)
        if len(ap.writes()) == count:
            bench.inbox.insert(0, hb(True))
    ap.on_set = on_set


@pytest.mark.parametrize("count", [1, 2, 3])
def test_arming_stops_the_job(bench, count):  # noqa: F811
    v, ap = bench.vehicle({n: 0 for n in "ABCDE"})
    arm_after(bench, ap, count)
    job = run(v, *[w(n, 1) for n in "ABCDE"])
    assert job.state == "failed" and "ARMED" in job.error
    assert [n for n, _v in ap.writes()] == list("ABCDE")[:count], "nothing may be written to an armed vehicle"


def test_armed_before_the_first_parameter(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    v._handle(hb(True))
    job = run(v, w("RTL_ALT_M", 30))
    assert job.state == "failed" and ap.writes() == [] and by_name(job) == {}


def test_results_of_an_aborted_job(bench):  # noqa: F811
    v, ap = bench.vehicle({n: 0 for n in "ABCDE"})
    arm_after(bench, ap, 2)
    job = run(v, *[w(n, 1) for n in "ABCDE"])
    assert {r["name"]: r["status"] for r in job.results if r["status"] == "written"} == {"A": "written", "B": "written"}
    assert job.error.endswith("already changed on the vehicle: A, B")


def test_bit_that_float32_cannot_carry_is_not_reported_as_the_same(bench):  # noqa: F811
    v, ap = bench.vehicle({"X": (1 << 25, I32), "Y": 0})
    r = by_name(run(v, w("X", 0, bits=1), w("Y", 1)))
    assert r["X"]["status"] == "failed" and r["Y"]["status"] == "written" and ap.writes() == [("Y", 1.0)]


def test_link_lost_before_the_second_list(bench):  # noqa: F811
    v, ap = bench.vehicle(BASE)

    def on_set(n, val):
        ap.store(n, val)
        v.last_heartbeat = bench.now - 10
    ap.on_set = on_set
    job = run(v, w("RTL_ALT_M", 30), w("NOT_THERE", 1))
    assert job.state == "failed" and "not connected" in job.error


def test_disconnect_during_the_job(bench):  # noqa: F811
    v, ap = bench.vehicle({n: 0 for n in "ABC"})

    def on_set(n, val):
        ap.queue(lambda: setattr(v, "conn", None))
    ap.on_set = on_set
    job = run(v, *[w(n, 1) for n in "ABC"])
    assert job.state == "failed" and job.error and len(ap.writes()) == 1


def test_job_does_not_continue_on_another_vehicle(bench):  # noqa: F811
    v, first = bench.vehicle({n: 0 for n in "ABC"})
    second = Autopilot(bench, {n: 5 for n in "ABC"}, sysid=2)

    def reconnect():                          # what connect() does, in the time the job waits for the answer of the first vehicle
        v.reset_state()
        v.conn = Conn(second)
        v._handle(hb(sysid=2))
        v.last_heartbeat = 1e9
        for n in second.table:
            v._handle(second.pv(n))
    first.on_set = lambda n, val: first.queue(reconnect)
    job = run(v, *[w(n, 1) for n in "ABC"])
    assert second.writes() == [] and job.state == "failed"


@pytest.mark.parametrize("bad", [w("RTL_ALT_M", None), w("RTL_ALT_M", "x"), {"value": 1}])
def test_malformed_request_fails_visibly(bench, bad):  # noqa: F811
    v, ap = bench.vehicle(BASE)
    job = run(v, bad)
    assert job.state == "failed" and job.error and ap.writes() == []


def test_nan_is_not_reported_as_written(bench):  # noqa: F811
    v, _ap = bench.vehicle({"X": 1})
    assert by_name(run(v, w("X", math.nan)))["X"]["status"] == "failed"


def test_value_outside_float32_fails_alone(bench):  # noqa: F811
    v, ap = bench.vehicle({n: 0 for n in "ABC"})
    job = run(v, w("A", 1), w("B", 1e39), w("C", 1))
    assert {r["name"]: r["status"] for r in job.results} == {"A": "written", "B": "failed", "C": "written"}


@pytest.mark.parametrize("ptype,value", [(F32, 0.1), (F32, 0.135), (F32, 1 / 3), (F32, 1234.567), (I8, 3), (I32, 921600)])
def test_second_run_changes_nothing(bench, ptype, value):  # noqa: F811
    """float32 rounding must not make the comparison fail: writing the same set twice sends it once."""
    v, ap = bench.vehicle({"X": (0, ptype)})
    assert by_name(run(v, w("X", value)))["X"]["status"] == "written"
    assert by_name(run(v, w("X", value)))["X"]["status"] == "same"
    assert len(ap.writes()) == 1 and v.params["X"] == struct.unpack("f", struct.pack("f", value))[0]


# ------------------------------------------------------------------ the job object
def test_start_write_registers_the_job(bench, monkeypatch):  # noqa: F811
    started = []
    v, ap = bench.vehicle(BASE)
    monkeypatch.setattr(vmod, "start_thread", lambda f, *a: started.append((f, a)))
    wanted, kept = [w("RTL_ALT_M", 30)], [{"name": "X", "reason": "simulator"}]
    job = v.start_write(wanted, kept)
    assert v.jobs == {job.id: job} and (job.state, job.total, job.done, job.kept) == ("running", 1, 0, kept)
    assert started == [(v._run_write, (job, wanted))] and ap.sent == []
    assert v.start_write(wanted).id != job.id and v.start_write(wanted).kept == []


def test_start_write_runs_in_the_background():
    """With the real thread starter: the caller gets the job back while it is still running."""
    v = vmod.Vehicle()
    v.conn, v.last_heartbeat = object(), 1e12
    gate, done = threading.Event(), threading.Event()

    def work(job, wanted):
        gate.wait(5)
        job.state = "done"
        done.set()
    v._run_write = work
    job = v.start_write([])
    assert job.state == "running"
    gate.set()
    assert done.wait(5) and v.jobs[job.id].state == "done"


def test_job_as_dict_is_a_copy():
    job = WriteJob("a", 3)
    d = job.as_dict()
    d["state"] = "x"
    assert job.state == "running"
    assert set(d) == {"id", "total", "state", "phase", "done", "results", "backup", "reboot_needed", "error", "kept"}
    assert WriteJob("b", 1).results is not job.results
