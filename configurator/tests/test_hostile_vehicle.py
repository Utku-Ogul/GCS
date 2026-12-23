"""The real server against a vehicle on a UDP port that sends nonsense, loses packets or falls silent in flight.

The other tests replace the link or the vehicle object. Here everything between the socket and the HTTP answer is real, so a value that
breaks only the JSON answer, or a transfer that never ends on a bad radio, is found."""
from __future__ import annotations

import json
import math
import os
import random
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from app.link import SOURCE_COMPONENT
from pymavlink import mavutil

M = mavutil.mavlink
ROOT = Path(__file__).resolve().parent.parent
NAN, INF = math.nan, math.inf
PARAMS = {"FRAME_CLASS": 1.0, "FS_GCS_ENABLE": 1.0, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 7.0, "FENCE_ALT_MAX": 100.0, "BATT_CAPACITY": 5000.0}
READS = ("/api/flight", "/api/vehicle", "/api/vehicle/params", "/api/flight/status", "/api/flight/mission", "/api/vehicle/jobs")


def free_port(kind=socket.SOCK_DGRAM) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Station:
    def __init__(self, folder: Path) -> None:
        self.port, self.log = free_port(socket.SOCK_STREAM), folder / "server.log"
        home = dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "GCS_DATA_DIR"), str(folder))
        with open(self.log, "wb") as out:
            self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
                                         cwd=ROOT, env={**os.environ, **home}, stdout=out, stderr=subprocess.STDOUT)
        end = time.monotonic() + 60
        while self("GET", "/api/version")[0] != 200:
            assert self.proc.poll() is None and time.monotonic() < end, self.log.read_text(encoding="utf-8", errors="replace")[-2000:]
            time.sleep(0.1)

    def __call__(self, method, path, body=None, mode="LOITER", timeout=60):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, data=None if body is None else json.dumps(body).encode(), headers={
            "X-GCS-Request": "1", "Content-Type": "application/json", "X-GCS-Seen-Mode": mode, "X-GCS-Seen-Age-Ms": "50"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")
        except OSError:
            return 0, None

    def wait(self, check, seconds=20.0, path="/api/flight"):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            got = self("GET", path)[1]
            if got is not None and check(got):
                return got
            time.sleep(0.1)
        raise AssertionError(f"not reached within {seconds} s: {got}")


class Air:
    """The radio of the vehicle. Not udpout of pymavlink: on Windows it occupies the port of the ground station as well, which then answers
    itself."""

    def __init__(self, port: int) -> None:
        self.to, self.mav = ("127.0.0.1", port), M.MAVLink(self, srcSystem=1, srcComponent=1)
        self.mav.robust_parsing = True
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.settimeout(0.2)

    def write(self, data) -> None:
        self.socket.sendto(data, self.to)

    def read(self) -> list:
        try:
            return self.mav.parse_buffer(self.socket.recv(2048)) or []
        except TimeoutError:
            return []


class Vehicle:
    """Answers like ArduCopter. loss: share of the packets lost in each direction. silent: hears and sends nothing."""

    def __init__(self, params=None, items=(), armed=False, loss=0.0, version=(4, 7, 0), log=b"", uid=0) -> None:
        self.params, self.items, self.armed, self.loss, self.version, self.log, self.uid = dict(params or PARAMS), list(items), armed, loss, version, log, uid
        self.mode, self.silent, self.running, self.heard, self.answers = 5, False, True, [], True
        self.random, self.lock, self.air = random.Random(7), threading.RLock(), Air(free_port())
        self.url = f"udpin:127.0.0.1:{self.air.to[1]}"
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._beat, self._listen)]
        for t in self.threads:
            t.start()

    def _lost(self) -> bool:
        return self.silent or self.random.random() < self.loss

    def send(self, name, *args) -> None:
        with self.lock:
            if not self._lost():
                try:
                    getattr(self.air.mav, name + "_send")(*args)
                except OSError:                  # nobody listens yet
                    pass

    def _beat(self) -> None:
        while self.running:
            self.send("heartbeat", M.MAV_TYPE_QUADROTOR, M.MAV_AUTOPILOT_ARDUPILOTMEGA, 1 | (128 if self.armed else 0), self.mode, 4)
            time.sleep(0.2)

    def _listen(self) -> None:
        while self.running:
            try:
                got = self.air.read()
            except OSError:                      # Windows: nobody listens yet
                time.sleep(0.05)
                continue
            for m in got:
                if not self._lost():
                    self.heard.append(m)
                    getattr(self, "on_" + m.get_type().lower(), lambda m: None)(m)

    def _param(self, name, index) -> None:
        self.send("param_value", name if isinstance(name, bytes) else name.encode(), self.params[name], 9, len(self.params), index)

    def on_param_request_list(self, _m) -> None:
        for i, name in enumerate(list(self.params)):
            self._param(name, i)

    def on_param_request_read(self, m) -> None:
        if 0 <= m.param_index < len(self.params):
            self._param(list(self.params)[m.param_index], m.param_index)

    def on_command_long(self, m) -> None:
        if m.command == M.MAV_CMD_REQUEST_MESSAGE and self.version:
            major, minor, patch = self.version
            self.send("autopilot_version", 0, major << 24 | minor << 16 | patch << 8 | 255, 0, 0, 0, bytes(8), bytes(8), bytes(8), 0, 0, self.uid)
        elif m.command == M.MAV_CMD_DO_SET_MODE:
            self.mode = int(m.param2)
        elif m.command == M.MAV_CMD_COMPONENT_ARM_DISARM:
            self.armed = m.param1 == 1
        if self.answers:
            self.send("command_ack", m.command, 0)

    def on_mission_request_list(self, m) -> None:
        self.send("mission_count", 254, SOURCE_COMPONENT, len(self.items), m.mission_type)

    def on_mission_request_int(self, m) -> None:
        if m.seq < len(self.items):
            self.send("mission_item_int", 254, SOURCE_COMPONENT, m.seq, *self.items[m.seq], m.mission_type)

    def on_mission_count(self, m) -> None:
        self.items, self.next = [None] * m.count, 0
        threading.Thread(target=self._ask_for_items, args=(m.mission_type,), daemon=True).start()

    def _ask_for_items(self, kind) -> None:         # like ArduPilot: the vehicle asks again when an item does not arrive
        while self.running and self.next < len(self.items):
            n = self.next
            self.send("mission_request_int", 254, SOURCE_COMPONENT, n, kind)
            end = time.monotonic() + 0.5
            while self.next == n and time.monotonic() < end:
                time.sleep(0.005)

    def on_mission_item_int(self, m) -> None:
        if m.seq != self.next:
            return self.send("mission_ack", 254, SOURCE_COMPONENT, M.MAV_MISSION_INVALID_SEQUENCE, m.mission_type)
        self.items[m.seq] = (m.frame, m.command, 0, 1, m.param1, m.param2, m.param3, m.param4, m.x, m.y, m.z)
        self.next += 1
        if self.next == len(self.items):
            self.send("mission_ack", 254, SOURCE_COMPONENT, 0, m.mission_type)

    def on_log_request_list(self, _m) -> None:
        self.send("log_entry", 1, 1, 1, 0, len(self.log))

    def on_log_request_data(self, m) -> None:
        for ofs in range(m.ofs, min(m.ofs + m.count, len(self.log)), 90):
            part = self.log[ofs:ofs + 90]
            self.send("log_data", 1, ofs, len(part), part.ljust(90, b"\0"))

    def stop(self) -> None:
        self.running = False
        for t in self.threads:
            t.join(2)
        self.air.socket.close()


@pytest.fixture(scope="module")
def gcs(tmp_path_factory):
    s = Station(tmp_path_factory.mktemp("station"))
    yield s
    s.proc.terminate()
    s.proc.wait(10)
    text = s.log.read_text(encoding="utf-8", errors="replace")
    assert "Traceback" not in text and "Exception in thread" not in text, text[-3000:]


@pytest.fixture
def fly(gcs):
    """fly(...) -> connected vehicle"""
    made = []

    def connect(**kw):
        v = Vehicle(**kw)
        made.append(v)
        code, body = gcs("POST", "/api/vehicle/connect", {"url": v.url, "baud": 115200})
        assert code == 200, body
        return v
    yield connect
    gcs("POST", "/api/vehicle/disconnect")
    for v in made:
        v.stop()


def everything_answers(gcs) -> None:
    assert {p: c for p in READS if (c := gcs("GET", p)[0]) != 200} == {}


# ------------------------------------------------------------------ nonsense
@pytest.mark.parametrize("name,value", [(n, NAN) for n in ("FS_GCS_ENABLE", "MAV_GCS_SYSID", "FENCE_TYPE", "FENCE_ALT_MAX", "FENCE_ENABLE", "BATT_CAPACITY")]
                         + [("FENCE_TYPE", INF), ("FENCE_ALT_MAX", INF), ("FENCE_ALT_MAX", 3e38)])
def test_parameter_that_is_no_number(gcs, fly, name, value):
    v = fly(params={**PARAMS, name: value})
    everything_answers(gcs)
    code, body = gcs("POST", "/api/flight/takeoff", {"alt": 5000.0})          # the limit cannot be read: that must not mean "no limit"
    assert code == 409 and body["detail"]["need_confirm"]
    assert not [m for m in v.heard if m.get_type() == "COMMAND_LONG" and m.command == M.MAV_CMD_NAV_TAKEOFF]


@pytest.mark.parametrize("params", [{b"\xff\xfe\x80BAD": 1.0}, {"": 1.0, "a b,c\n": 2.0}], ids=["bytes", "odd"])
def test_parameter_names_that_are_no_names(gcs, fly, params):
    fly(params={**PARAMS, **params})
    everything_answers(gcs)


@pytest.mark.parametrize("version", [None, (0, 0, 0), (255, 255, 255)])
def test_firmware_version_that_does_not_exist(gcs, fly, version):
    fly(version=version)
    everything_answers(gcs)
    assert gcs("POST", "/api/generate", {"components": {"battery": {"capacity_mah": 5000, "cells": 4}}})[0] == 200


def test_mission_with_values_that_are_no_numbers(gcs, fly):
    fly(items=[(3, 16, 0, 1, 0.0, NAN, 0.0, NAN, 400000000, 300000000, 50.0)] * 3)          # NaN is a normal "keep the heading"; the first is home
    code, body = gcs("GET", "/api/flight/mission")
    assert code == 200 and len(body["result"]["items"]) == 2


def test_telemetry_that_is_no_number(gcs, fly):
    v = fly(armed=True)
    for bad in (NAN, INF, -INF, 3e38):
        v.send("attitude", 0, bad, bad, bad, bad, bad, bad)
        v.send("vfr_hud", bad, bad, 0, 0, bad, bad)
        v.send("ekf_status_report", 0, bad, bad, bad, bad, bad)
        v.send("vibration", 0, bad, bad, bad, 0, 0, 0)
        v.send("named_value_float", 0, b"\xff\xff", bad)
        time.sleep(0.1)
        everything_answers(gcs)
    with v.lock:
        for _i in range(200):
            v.air.write(v.random.randbytes(v.random.randint(1, 280)))
    everything_answers(gcs)
    assert gcs("POST", "/api/flight/mode", {"mode": "RTL"})[0] == 200


# ------------------------------------------------------------------ bad radio
def test_radio_that_loses_every_seventh_packet(gcs, fly):
    v = fly(params={**PARAMS, **{f"TEST_{i}": float(i) for i in range(80)}}, loss=0.15, log=random.Random(1).randbytes(9_000))
    gcs.wait(lambda s: s["params_complete"], 40)
    assert {p["name"]: p["value"] for p in gcs("GET", "/api/vehicle/params")[1]} == pytest.approx(v.params)
    items = [{"command": 16, "lat": 40 + i * 1e-4, "lon": 30.0, "alt": 20.0} for i in range(12)]
    code, body = gcs("POST", "/api/flight/mission", {"items": items, "confirm": True})
    assert code == 200 and body["verified"], body
    assert [it[8] for it in v.items[1:]] == [round((40 + i * 1e-4) * 1e7) for i in range(12)]          # the first is home
    for mode, number in (("GUIDED", 4), ("LOITER", 5), ("RTL", 6)):
        code, body = gcs("POST", "/api/flight/mode", {"mode": mode}, mode=gcs("GET", "/api/flight")[1]["mode"])
        assert code == 200 and v.mode == number, body
    assert gcs("GET", "/api/vehicle/logs")[0] == 200
    code, job = gcs("POST", "/api/vehicle/logs/download", {"id": 1})
    assert code == 200, job
    job = gcs.wait(lambda j: j["state"] != "running", 30, f"/api/vehicle/logs/jobs/{job['id']}")
    assert job["state"] == "done" and job["done"] == len(v.log), job


# ------------------------------------------------------------------ silence in flight
def test_vehicle_falls_silent_and_comes_back(gcs, fly):
    v = fly(armed=True)
    v.silent = True
    gcs.wait(lambda s: not s["connected"], 10)
    start = time.monotonic()
    assert gcs("POST", "/api/flight/arm", {"arm": True})[0] == 409          # nothing new while nothing is heard
    code, body = gcs("POST", "/api/flight/mode", {"mode": "RTL"})
    assert code == 409 and "may have received it" in body["detail"]
    assert time.monotonic() - start < 6, "the operator must not wait"
    v.silent = False
    gcs.wait(lambda s: s["connected"] and s["armed"], 10)
    assert gcs("POST", "/api/flight/mode", {"mode": "RTL"})[0] == 200 and v.mode == 6


def test_vehicle_hears_us_while_we_hear_nothing(gcs, fly):
    v = fly(armed=True)
    v.send = lambda *a: None                   # only the way down is broken
    gcs.wait(lambda s: not s["connected"], 10)
    assert gcs("POST", "/api/flight/mode", {"mode": "RTL"})[0] == 409
    assert v.mode == 6


# ------------------------------------------------------------------ two commands, answers lost
@pytest.mark.parametrize("first,then,command", [
    (("/api/flight/mode", {"mode": "GUIDED"}), ("/api/flight/mode", {"mode": "RTL"}), M.MAV_CMD_DO_SET_MODE),
    (("/api/flight/arm", {"arm": True}), ("/api/flight/emergency-stop", {"confirm": "STOP MOTORS"}), M.MAV_CMD_COMPONENT_ARM_DISARM)], ids=["mode", "arm"])
def test_older_command_that_is_still_repeated_never_undoes_the_newer_one(gcs, fly, first, then, command):
    v = fly()
    v.answers = False
    old = threading.Thread(target=gcs, args=("POST", *first))
    old.start()
    time.sleep(0.7)
    gcs("POST", *then)
    old.join()
    sent = [(m.param1, m.param2) for m in v.heard if m.get_type() == "COMMAND_LONG" and m.command == command]
    start = next(i for i, p in enumerate(sent) if p != sent[0])
    assert start >= 1 and set(sent[start:]) == {sent[-1]} != {sent[0]}, sent
    assert v.mode == 6 if command == M.MAV_CMD_DO_SET_MODE else not v.armed


# ------------------------------------------------------------------ another vehicle on the same link
def test_battery_moved_to_another_vehicle_with_the_same_id(gcs, fly):
    v = fly(params={**PARAMS, "FENCE_ALT_MAX": 400.0}, uid=1)
    v.silent = True                            # switched off; the radio of the ground station stays connected
    gcs.wait(lambda s: not s["connected"], 10)
    v.params, v.uid = {**PARAMS, "FENCE_ALT_MAX": 30.0, "FS_GCS_ENABLE": 0.0}, 2
    v.silent = False
    gcs.wait(lambda s: any("ANOTHER VEHICLE" in m["text"] for m in s["messages"]) and s["params_complete"], 20)
    params = {p["name"]: p["value"] for p in gcs("GET", "/api/vehicle/params")[1]}
    assert params["FENCE_ALT_MAX"] == 30 and params["FS_GCS_ENABLE"] == 0
    assert gcs("POST", "/api/flight/takeoff", {"alt": 100.0})[0] == 409          # 400 m was the limit of the other one
