"""DataFlash log download (MAVLink LOG protocol) with a fake vehicle; lost chunks and safety rules."""
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import logs as logs_mod
from app.logs import LOGS
from app.main import app
from app.vehicle import VEHICLE, VehicleError
from fakes import fake_vehicle
from platform_checks import assert_private

H = {"X-GCS-Request": "1"}


def msg(kind, **kw):
    return SimpleNamespace(get_type=lambda: kind, **kw)


class LogMav:
    """Vehicle side: two logs; 'loses' some chunks on the first full request."""
    def __init__(self, data: dict[int, bytes], drop=frozenset(), erase_works=True):
        self.data, self.drop, self.erase_works = data, set(drop), erase_works
        self.sent = []

    def _feed(self, m):
        with VEHICLE._cv:
            LOGS.handle(m)
            VEHICLE._cv.notify_all()

    def __getattr__(self, name):
        def send(*a):
            self.sent.append((name, a))
            if name == "log_request_list_send":
                if not self.data:
                    self._feed(msg("LOG_ENTRY", id=0, num_logs=0, last_log_num=0, time_utc=0, size=0))
                for i, b in self.data.items():
                    self._feed(msg("LOG_ENTRY", id=i, num_logs=len(self.data), last_log_num=max(self.data),
                                   time_utc=1_700_000_000, size=len(b)))
            elif name == "log_request_data_send":
                lid, ofs, count = a[2], a[3], a[4]
                b = self.data[lid]
                end = min(len(b), ofs + count)
                for o in range(ofs, end, 90):
                    if o in self.drop:
                        self.drop.discard(o)          # lost only once
                        continue
                    chunk = b[o:o + 90]
                    self._feed(msg("LOG_DATA", id=lid, ofs=o, count=len(chunk), data=list(chunk) + [0] * (90 - len(chunk))))
            elif name == "log_erase_send" and self.erase_works:
                self.data.clear()
        return send


@pytest.fixture
def logdir(tmp_path, monkeypatch):
    monkeypatch.setattr(logs_mod, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(logs_mod, "summarize", lambda p: {"ok": True})
    return tmp_path / "logs"


def run(mav_obj, fn, armed=False):
    with fake_vehicle(armed=armed):
        VEHICLE.conn.mav = mav_obj
        return fn()


def wait_job(job, t=10):
    end = time.time() + t
    while job.state == "running" and time.time() < end:
        time.sleep(0.05)
    return job


def test_list_and_download_with_lost_chunks(logdir):
    data = {1: bytes(range(256)) * 40, 2: b"\xa3\x95" * 1000}           # 10240 and 2000 bytes
    mav = LogMav(data, drop={90, 900, 5040, 10170})                    # including the last chunk
    def go():
        lst = LOGS.list()
        assert [e["id"] for e in lst] == [1, 2] and lst[0]["size"] == 10240
        job = wait_job(LOGS.start_download(1))
        return job
    job = run(mav, go)
    assert job.state == "done", job.error
    assert (logdir / job.file).read_bytes() == data[1]                  # identical byte for byte
    assert_private(logdir / job.file)              # readable only by the owner
    rerequests = [a for n, a in mav.sent if n == "log_request_data_send" and a[3] != 0]
    assert rerequests, "lost chunks must be requested again"


def test_empty_log_list(logdir):
    assert run(LogMav({}), LOGS.list) == []


def test_armed_vehicle_blocks_download_and_erase(logdir):
    for fn in (LOGS.list, LOGS.erase_all):
        with pytest.raises(VehicleError, match="ARM"):
            run(LogMav({1: b"x" * 100}), fn, armed=True)


def test_unknown_log_id_rejected(logdir):
    def go():
        LOGS.list()
        LOGS.start_download(99)
    with pytest.raises(VehicleError, match="is not in the list"):
        run(LogMav({1: b"x" * 100}), go)


def test_erase_needs_confirm_and_verifies(logdir):
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    with fake_vehicle():
        VEHICLE.conn.mav = LogMav({1: b"x" * 100})
        r = c.post("/api/vehicle/logs/erase", json={}, headers=H)
        assert r.status_code == 409 and r.json()["detail"]["need_confirm"]
        r = c.post("/api/vehicle/logs/erase", json={"confirm": True}, headers=H)
        assert r.status_code == 200 and r.json()["result"] == 0


def test_log_file_endpoint_blocks_traversal(logdir):
    logdir.mkdir()
    (logdir / "20260101-000000_log3.bin").write_bytes(b"abc")
    (logdir.parent / "secret.txt").write_text("secret", encoding="utf-8")
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    assert c.get("/api/logs/files/20260101-000000_log3.bin").content == b"abc"
    assert [f["name"] for f in c.get("/api/logs/files").json()] == ["20260101-000000_log3.bin"]
    for bad in ("..%2Fsecret.txt", "secret.txt", "20260101-000000_log3.bin.txt"):
        assert c.get(f"/api/logs/files/{bad}").status_code == 404
    assert c.post("/api/vehicle/logs/download", json={"id": -1}, headers=H).status_code == 422
    assert c.post("/api/vehicle/logs/download", json={"id": "1"}, headers=H).status_code == 422


def test_corrupt_log_summary_is_not_500(tmp_path, monkeypatch):
    monkeypatch.setattr(logs_mod, "LOG_DIR", tmp_path)
    (tmp_path / "20260101-000000_log4.bin").write_bytes(b"\x00garbage" * 50)
    r = TestClient(app, base_url="http://127.0.0.1:8080").get("/api/logs/files/20260101-000000_log4.bin/summary")
    assert r.status_code in (200, 422)
