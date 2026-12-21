#!/usr/bin/env python3
"""How light is the program? Starts it and reports start-up time, memory, threads and CPU, first idle, then with a simulated
vehicle (about 60 messages per second) and one browser polling. Takes about 25 s. Linux and Windows, standard library + pymavlink.

    python tools/measure.py dist/GCS-0.1.0-linux-x86_64/gcs        (default: python -m app.launcher)
    python tools/measure.py --check --json result.json --package dist/GCS-....tar.gz <program>

--check fails on limits that are far above what was measured, so only a real regression trips them, not a slow CI machine.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
# name -> (unit, limit). Measured on a Linux laptop in December 2026: start-up 0.35 s, 71 MB and 2 threads idle, 71 MB and 5 threads
# with a vehicle, CPU 0.1 % idle and 1.8 % with a vehicle, 23 MB packed, 60 MB unpacked. The limits are about three times that for
# sizes and memory, and 20 times or more for time and CPU, because a shared runner may be slow or scan every file for viruses.
LIMITS = {"start-up": ("s", 20), "idle memory": ("MB", 250), "idle threads": ("", 40), "idle CPU": ("% of a core", 10),
          "flying memory": ("MB", 300), "flying threads": ("", 50), "flying CPU": ("% of a core", 40),
          "package": ("MB", 60), "unpacked": ("MB", 150)}


# ================================================================= reading a process
def linux_usage(pid: int) -> tuple[float, int, float]:
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()
    return (int(re.search(r"VmRSS:\s+(\d+)", status)[1]) / 1024, int(re.search(r"Threads:\s+(\d+)", status)[1]),
            (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"))


def windows_usage(pid: int) -> tuple[float, int, float]:
    import ctypes
    from ctypes import wintypes as w

    class Memory(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "peak_working_set", "working_set", "a", "b", "c", "d", "pagefile", "peak_pagefile")]

    class Entry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("thread", w.DWORD), ("owner", w.DWORD),
                    ("base", w.LONG), ("delta", w.LONG), ("flags", w.DWORD)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD]
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    k.Thread32First.argtypes = k.Thread32Next.argtypes = [w.HANDLE, ctypes.c_void_p]
    h = k.OpenProcess(0x1000 | 0x0010, False, pid)               # query limited information, read memory counters
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        mem = Memory(ctypes.sizeof(Memory))
        times = [w.FILETIME() for _i in range(4)]
        if not k.K32GetProcessMemoryInfo(h, ctypes.byref(mem), ctypes.sizeof(mem)) or not k.GetProcessTimes(h, *map(ctypes.byref, times)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.CloseHandle(h)
    snap, entry, threads = k.CreateToolhelp32Snapshot(0x4, 0), Entry(ctypes.sizeof(Entry)), 0
    more = k.Thread32First(snap, ctypes.byref(entry))
    while more:
        threads += entry.owner == pid
        more = k.Thread32Next(snap, ctypes.byref(entry))
    k.CloseHandle(snap)
    return mem.working_set / 1024 ** 2, threads, sum((t.dwHighDateTime << 32 | t.dwLowDateTime) for t in times[2:]) / 1e7


usage = windows_usage if WINDOWS else linux_usage


def window(pid: int, seconds: float) -> tuple[float, int, float]:
    t0, cpu0 = time.perf_counter(), usage(pid)[2]
    time.sleep(seconds)
    memory, threads, cpu1 = usage(pid)
    return round(memory, 1), threads, round(100 * (cpu1 - cpu0) / (time.perf_counter() - t0), 2)


# ================================================================= the simulated load
def request(url: str, body=None) -> bytes:
    r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                               headers={"X-GCS-Request": "1", "Content-Type": "application/json", "X-GCS-Client": "measure-0123456789"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=30) as f:
        return f.read()


def vehicle(port: int, stop: threading.Event) -> None:
    os.environ.setdefault("MAVLINK20", "1")
    from pymavlink.dialects.v20 import ardupilotmega as m
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.setblocking(False)

    class Out:
        def write(self, b):
            s.sendto(b, ("127.0.0.1", port))
    craft, rx, n = m.MAVLink(Out(), srcSystem=1, srcComponent=1), m.MAVLink(None), 0
    rx.robust_parsing = True
    while not stop.wait(0.05):
        n += 1
        if n % 10 == 1:
            craft.heartbeat_send(m.MAV_TYPE_QUADROTOR, m.MAV_AUTOPILOT_ARDUPILOTMEGA, 1, 0, 3)
            craft.sys_status_send(0, 0, 0, 100, 16000, 100, 90, 0, 0, 0, 0, 0, 0)
        craft.attitude_send(n * 50, 0.01, 0.02, 1.0, 0, 0, 0)
        craft.global_position_int_send(n * 50, 400000000 + n, 300000000, 900000, 10000, 0, 0, 0, 9000)
        craft.vfr_hud_send(5, 5, 90, 30, 10, 0)
        try:
            while True:
                for msg in rx.parse_buffer(s.recv(4096)) or []:
                    if msg.get_type() == "PARAM_REQUEST_LIST":
                        craft.param_value_send(b"FRAME_CLASS", 1.0, m.MAV_PARAM_TYPE_REAL32, 1, 0)
        except OSError:
            pass


# =================================================================
def measure(cmd: list[str], package: str | None) -> dict:
    out: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="gcs-measure-", ignore_cleanup_errors=True) as tmp:
        env = {**os.environ, "GCS_DATA_DIR": tmp, "GCS_SETTINGS_FILE": os.path.join(tmp, "s.json"),
               "GCS_SIGNING_FILE": os.path.join(tmp, "k.json"), "PYTHONUTF8": "1"}
        env.pop("GCS_LOG_DIR", None)
        t0 = time.perf_counter()
        p = subprocess.Popen([*cmd, "--port", "0", "--no-browser"], cwd=ROOT, env=env, stdout=subprocess.PIPE, encoding="utf-8", errors="replace",
                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0)
        stop = threading.Event()
        try:
            url = re.search(r"http://\S+", p.stdout.readline())[0]
            while True:
                try:
                    request(url + "/api/version")
                    break
                except OSError:
                    if time.perf_counter() - t0 > 60:
                        raise
                    time.sleep(0.02)
            out["start-up"] = round(time.perf_counter() - t0, 2)
            request(url + "/fly.html")
            time.sleep(2)
            out["idle memory"], out["idle threads"], out["idle CPU"] = window(p.pid, 8)

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            threading.Thread(target=vehicle, args=(port, stop), daemon=True).start()
            request(url + "/api/vehicle/connect", {"url": f"udpin:127.0.0.1:{port}", "baud": 115200})

            def browser():
                while not stop.wait(0.25):
                    request(url + "/api/flight")
            threading.Thread(target=browser, daemon=True).start()
            time.sleep(2)
            out["flying memory"], out["flying threads"], out["flying CPU"] = window(p.pid, 8)
        finally:
            stop.set()
            time.sleep(0.3)
            p.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    if package:
        out["package"] = round(Path(package).stat().st_size / 1e6, 1)
        out["unpacked"] = round(sum(f.stat().st_size for f in Path(cmd[0]).resolve().parent.rglob("*") if f.is_file()) / 1e6, 1)
    return out


def table(results: list[dict]) -> str:
    """Markdown, one column per system."""
    lines = ["| | " + " | ".join(r["system"] for r in results) + " | Limit |", "|---" * (len(results) + 2) + "|"]
    for name, (unit, limit) in LIMITS.items():
        if any(name in r["values"] for r in results):
            lines.append(f"| {name}{f' ({unit})' if unit else ''} | " + " | ".join(str(r["values"].get(name, "-")) for r in results) + f" | {limit} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("program", nargs="?", help="the packaged program (default: from source)")
    ap.add_argument("--package", help="the archive, to report its size")
    ap.add_argument("--json", help="also write the result here")
    ap.add_argument("--check", action="store_true", help="exit status 1 if a limit is exceeded")
    ap.add_argument("--table", nargs="+", metavar="JSON", help="only print results of earlier runs side by side")
    a = ap.parse_args()
    if a.table:
        print(table([json.loads(Path(f).read_text(encoding="utf-8")) for f in a.table]))
        return 0
    cmd = [str(Path(a.program).resolve())] if a.program else [sys.executable, "-m", "app.launcher"]
    result = {"system": f"{platform.system()} ({'package' if a.program else 'source'})", "values": measure(cmd, a.package)}
    print(table([result]))
    if a.json:
        Path(a.json).write_text(json.dumps(result), encoding="utf-8")
    over = [k for k, v in result["values"].items() if v > LIMITS[k][1]]
    if over:
        print("above the limit: " + ", ".join(over))
    return 1 if over and a.check else 0


if __name__ == "__main__":
    sys.exit(main())
