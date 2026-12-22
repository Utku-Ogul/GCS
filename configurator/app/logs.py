"""DataFlash logs (.bin flight logs on the vehicle) — MAVLink LOG protocol.

List: LOG_REQUEST_LIST → LOG_ENTRY (id, size, time). Download: LOG_REQUEST_DATA → LOG_DATA (90-byte chunks);
lost chunks are requested again from the gap table. ArduPilot ignores log requests while ARMED, so
downloading/erasing is only done while DISARMED. A downloaded log is stored on the server and summarised.
"""
from __future__ import annotations

import math
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from pymavlink import mavutil

from . import platform_files
from .telemetry import listing
from .vehicle import VEHICLE, Vehicle, VehicleError
from .i18n import _, start_thread

M = mavutil.mavlink
LOG_DIR = platform_files.LOG_DIR
CHUNK = 90
NAME_RE = re.compile(r"^[0-9]{8}-[0-9]{6}_log[0-9]{1,5}\.bin$")
MAX_LOG_BYTES = 2 * 1024 ** 3          # logs above 2 GB are not kept in memory


@dataclass
class LogJob:
    id: str
    log_id: int
    total: int
    state: str = "running"             # running | done | failed | cancelled
    done: int = 0
    rate: float = 0.0                  # B/s
    file: str | None = None
    summary: dict | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Logs:
    def __init__(self, vehicle: Vehicle) -> None:
        self.v = vehicle
        self.entries: dict[int, dict] = {}
        self._listed: tuple | None = None     # (link, system) the entries belong to
        self.jobs: dict[str, LogJob] = {}
        self._dl: dict | None = None          # running download: {"id", "buf", "got"(set of ofs), "end", "last"}
        self._cancel = threading.Event()
        self._lock = threading.Lock()         # one list/download/erase at a time
        vehicle.hooks.append(self.handle)

    # called from the read loop (vehicle._cv held): must be fast
    def handle(self, msg) -> None:
        if self.v.conn is None:               # from a recording that is being played
            return
        t = msg.get_type()
        if t == "LOG_ENTRY":
            # without logs the vehicle sends a single entry with num_logs=0; key -1 marks "an answer arrived"
            if msg.num_logs and msg.size:
                self.entries[msg.id] = {"id": msg.id, "size": msg.size, "time_utc": msg.time_utc,
                                        "num_logs": msg.num_logs, "last_log_num": msg.last_log_num}
            self.entries.setdefault(-1, {})["num_logs"] = msg.num_logs
        elif t == "LOG_DATA":
            d = self._dl
            if d is None or msg.id != d["id"] or msg.ofs in d["got"] or msg.ofs >= d["size"] or msg.ofs % CHUNK:
                return
            want = min(CHUNK, d["size"] - msg.ofs)
            n = min(msg.count, want)
            d["buf"][msg.ofs:msg.ofs + n] = bytes(msg.data[:n])
            if n < want:                      # end of the log, or the vehicle could not read its card: not received yet
                d["end"] = msg.ofs + n
                return
            d["got"].add(msg.ofs)
            d["bytes"] += n
            d["last"] = time.monotonic()

    def _need(self, allow_armed: bool = False) -> None:
        if not self.v.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.v.armed and not allow_armed:
            raise VehicleError(_("The vehicle is ARMED: logs can only be downloaded/erased while DISARMED (ArduPilot rule)"))

    # ------------------------------------------------------------------ list
    def list(self, timeout: float = 6.0) -> list[dict]:
        self._need()
        if self._dl:
            raise VehicleError(_("A log download is running"))
        with self._lock:
            v = self.v
            self.entries, self._listed = {}, (v.conn, v.target_system)
            for _i in range(3):
                v.conn.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                if v._wait(lambda: -1 in self.entries, 2):
                    break
            else:
                raise VehicleError(_("The vehicle did not answer the log list request"))
            want = self.entries[-1].get("num_logs", 0)
            v._wait(lambda: len(self.entries) - 1 >= want, timeout)
            if len(self.entries) - 1 < want:      # request the missing entries one by one
                for _i in range(2):
                    v.conn.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                    if v._wait(lambda: len(self.entries) - 1 >= want, 3):
                        break
            v.conn.mav.log_request_end_send(v.target_system, v.target_component)
            out = sorted((e for k, e in self.entries.items() if k >= 0), key=lambda e: e["id"])
        return out

    # ------------------------------------------------------------------ download
    def start_download(self, log_id: int) -> LogJob:
        self._need()
        e = self.entries.get(log_id)
        if not e or self._listed != (self.v.conn, self.v.target_system):
            raise VehicleError(_("Log {log_id} is not in the list — refresh the list first", log_id=log_id))
        if e["size"] > MAX_LOG_BYTES:
            raise VehicleError(_("The log is too large (above 2 GB) — copy it from the SD card on a computer"))
        if any(j.state == "running" for j in self.jobs.values()):
            raise VehicleError(_("Another log is being downloaded"))
        job = LogJob(id=uuid.uuid4().hex[:8], log_id=log_id, total=e["size"])
        self.jobs = {k: j for k, j in self.jobs.items() if j.state == "running" or time.time() - j.started < 3600}
        self.jobs[job.id] = job
        self._cancel.clear()
        start_thread(self._run, job)
        return job

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self, job: LogJob) -> None:
        v = self.v
        size = job.total
        d = {"id": job.log_id, "size": size, "buf": bytearray(size), "got": set(), "bytes": 0, "end": None,
             "last": time.monotonic()}
        t0 = time.monotonic()
        try:
            with self._lock:
                self._dl = d
                v.conn.mav.log_request_data_send(v.target_system, v.target_component, job.log_id, 0, 0xFFFFFFFF)
                need = set(range(0, size, CHUNK))
                retries = received = 0
                while True:
                    time.sleep(0.25)
                    job.done = min(d["bytes"], size)
                    job.rate = job.done / max(time.monotonic() - t0, 0.01)
                    if self._cancel.is_set():
                        job.state = "cancelled"
                        return
                    if not v.connected:
                        raise VehicleError(_("Link lost"))
                    if v.armed:
                        raise VehicleError(_("The vehicle was ARMED — download stopped"))
                    if len(d["got"]) >= len(need):
                        break
                    if d["bytes"] != received:
                        retries, received = 0, d["bytes"]
                    if time.monotonic() - d["last"] > 1.0:      # the stream stopped: request again from the first missing block
                        missing = sorted(need - d["got"])
                        retries += 1
                        if retries > 60:
                            raise VehicleError(_("The log could not be completed ({missing} chunks missing)", missing=len(missing)))
                        start = missing[0]
                        # LOG_ENTRY.size may be approximate: the vehicle insists that the log ends here and never sent more
                        if retries > 10 and d["end"] and start <= d["end"] < start + CHUNK and len(d["got"]) * CHUNK == start:
                            size = d["end"]
                            break
                        # request the contiguous missing range (at most ~64 KB)
                        end = start
                        for o in missing[1:]:
                            if o != end + CHUNK or o - start >= 65536:
                                break
                            end = o
                        v.conn.mav.log_request_data_send(v.target_system, v.target_component, job.log_id,
                                                         start, end - start + CHUNK)
                        d["last"] = time.monotonic()
                v.conn.mav.log_request_end_send(v.target_system, v.target_component)
            name = f"{time.strftime('%Y%m%d-%H%M%S')}_log{job.log_id}.bin"
            path = LOG_DIR / name
            platform_files.write_private(path, bytes(d["buf"][:size]))
            job.done = size
            job.file = name
            try:
                job.summary = summarize(path)
            except Exception as e:      # corrupt/incomplete log: the file can still be downloaded
                job.summary = {"error": _("The summary could not be created: {e}", e=e)}
            if size < job.total:
                note = _("The vehicle ended the log early: {size} of {total} bytes", size=size, total=job.total)
                if "error" in job.summary:
                    job.summary["error"] += " — " + note
                else:
                    job.summary.setdefault("notes", []).append(note)
            job.state = "done"
        except VehicleError as e:
            job.state, job.error = "failed", str(e)
        except Exception as e:          # noqa: BLE001
            job.state, job.error = "failed", _("Unexpected error: {e}", e=e)
        finally:
            self._dl = None
            if job.state != "done":
                try:
                    v.conn.mav.log_request_end_send(v.target_system, v.target_component)
                except Exception:
                    pass

    # ------------------------------------------------------------------ erase
    def erase_all(self) -> int:
        self._need()
        if self._dl:
            raise VehicleError(_("A log download is running"))
        v = self.v
        with self._lock:
            v.conn.mav.log_erase_send(v.target_system, v.target_component)
        time.sleep(1.5)                 # the vehicle sends no confirmation: read the list again to verify
        left = self.list()
        return len(left)

    # ------------------------------------------------------------------ files on the server
    @staticmethod
    def files() -> list[dict]:
        return sorted(listing(LOG_DIR, NAME_RE), key=lambda x: x["name"], reverse=True)

    @staticmethod
    def file_path(name: str) -> Path:
        if not NAME_RE.match(name):
            raise VehicleError(_("Invalid file name"))
        p = LOG_DIR / name
        if p.is_symlink() or not p.is_file():
            raise VehicleError(_("File not found"))
        return p


def summarize(path: Path) -> dict:
    """Short summary of a DataFlash log for the operator: duration, altitude, battery, modes, errors, vibration."""
    from pymavlink import DFReader
    with DFReader.DFReader_binary(str(path), zero_time_base=True) as r:      # closed again: Windows cannot delete an open file
        return _summary(r)


def _num(m, name: str) -> float | None:
    """ArduPilot logs NaN for what it does not know (Curr and CurrTot without a current sensor)."""
    v = getattr(m, name, None)
    return v if isinstance(v, (int, float)) and math.isfinite(v) else None


def _summary(r) -> dict:
    want = {"BARO", "CTUN", "BAT", "MODE", "ERR", "MSG", "VIBE", "GPS", "EV"}
    t_first = t_last = None
    max_alt = None
    min_v = None
    max_cur = None
    used_mah = None
    modes: list[str] = []
    errs: list[str] = []
    msgs: list[str] = []
    vibe = [0.0, 0.0, 0.0]
    clip = 0
    max_sats = 0
    vehicle = None
    n = 0
    while True:
        m = r.recv_match(type=want)
        if m is None:
            break
        n += 1
        t = getattr(m, "_timestamp", None)
        if t is not None:
            t_first = t if t_first is None else t_first
            t_last = t
        k = m.get_type()
        if k == "CTUN" and (alt := _num(m, "Alt")) is not None:
            max_alt = alt if max_alt is None else max(max_alt, alt)
        elif k == "BAT":
            volt, cur, mah = _num(m, "Volt"), _num(m, "Curr"), _num(m, "CurrTot")
            if volt is not None and volt > 1:
                min_v = volt if min_v is None else min(min_v, volt)
            if cur is not None:
                max_cur = cur if max_cur is None else max(max_cur, cur)
            if mah is not None:
                used_mah = mah
        elif k == "MODE":
            name = r.flightmode if hasattr(r, "flightmode") else str(getattr(m, "Mode", "?"))
            if not modes or modes[-1] != name:
                modes.append(name)
        elif k == "ERR":
            errs.append(_("Subsystem {Subsys} code {ECode}", Subsys=m.Subsys, ECode=m.ECode))
        elif k == "MSG":
            text = str(getattr(m, "Message", ""))
            if vehicle is None and text.startswith(("ArduCopter", "ArduPlane", "ArduRover", "ArduSub")):
                vehicle = text
            if re.search(r"(?i)error|fail|crash|failsafe|ekf|bad|warn|lost|emergency", text):
                msgs.append(text)
        elif k == "VIBE":
            vibe = [max(old, _num(m, axis) or 0.0) for old, axis in zip(vibe, ("VibeX", "VibeY", "VibeZ"))]
            clip = max(clip, int(getattr(m, "Clip", 0) or getattr(m, "Clip0", 0) or 0))
        elif k == "GPS":
            max_sats = max(max_sats, int(getattr(m, "NSats", 0) or 0))
    dur = (t_last - t_first) if t_first is not None and t_last is not None else 0
    notes = []
    if max(vibe) > 30:
        notes.append(_("High vibration (up to {vibe:.0f} m/s² — above 30 is a problem)", vibe=max(vibe)))
    if clip > 0:
        notes.append(_("IMU clipping {clip} — the vibration exceeded the sensor limit", clip=clip))
    if errs:
        notes.append(_("{errs} error records (ERR)", errs=len(errs)))
    return {"duration_s": round(dur, 1), "max_alt_m": None if max_alt is None else round(max_alt, 1),
            "min_voltage": None if min_v is None else round(min_v, 2), "max_current": None if max_cur is None else round(max_cur, 1),
            "used_mah": None if used_mah is None else round(used_mah), "modes": modes[:40], "errors": errs[:40],
            "messages": msgs[:40], "vibe_max": [round(x, 1) for x in vibe], "clip": clip, "max_sats": max_sats,
            "vehicle": vehicle, "records": n, "notes": notes}


LOGS = Logs(VEHICLE)
