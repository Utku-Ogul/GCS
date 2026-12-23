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
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from pymavlink import mavutil

from . import platform_files
from .telemetry import listing
from .vehicle import VEHICLE, Vehicle, VehicleError
from .i18n import N_, _, start_thread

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
        self._left: int | None = None         # system that may still be sending a log we stopped waiting for
        self._ended = self._heard = 0.0       # when it was told to stop, and when its last block arrived
        vehicle.hooks.append(self.handle)
        vehicle.before_close.append(self.leave)

    # called from the read loop (vehicle._cv held): must be fast
    def handle(self, msg) -> None:
        if self.v.conn is None:               # from a recording that is being played
            return
        t = msg.get_type()
        if t == "LOG_ENTRY":
            # without logs the vehicle sends a single entry with num_logs=0; key -1 marks "an answer arrived"
            if msg.num_logs:                  # size 0: an empty log or a gap in the numbers
                self.entries[msg.id] = {"id": msg.id, "size": msg.size, "time_utc": msg.time_utc,
                                        "num_logs": msg.num_logs, "last_log_num": msg.last_log_num}
            self.entries.setdefault(-1, {})["num_logs"] = msg.num_logs
        elif t == "LOG_DATA":
            d = self._dl
            if d is None or msg.id != d["id"]:
                return self._stray()
            if msg.ofs in d["got"] or msg.ofs >= d["size"] or msg.ofs % CHUNK:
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

    def _stray(self) -> None:
        """A log nobody here waits for any more. The vehicle sends it to the end unless it is told to stop: until then it answers no other
        log request, refuses to arm ("Downloading logs") and fills the link. The request to stop can get lost, so it is repeated."""
        now = time.monotonic()
        if self._left is None or self._left != self.v.target_system:
            return
        if self._ended and now - self._heard > 5:        # it did stop: this is the download of another ground station
            self._left = None
            return
        self._heard = now
        if now - self._ended > 1:
            self._ended = now
            start_thread(self._end)                     # the read loop does not wait for the port

    def _end(self) -> None:
        try:
            self.v.mav.log_request_end_send(self.v.target_system, self.v.target_component)
        except Exception:                               # noqa: BLE001 - the link is gone
            pass

    def leave(self) -> None:
        """Before the link is closed on purpose."""
        if self._dl is not None:
            self.cancel()
            self._end()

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
                v.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                if v._wait(lambda: -1 in self.entries, 2):
                    break
                self._end()          # it does not answer while it is sending a log, for example one that was started before a restart of this program
            else:
                raise VehicleError(_("The vehicle did not answer the log list request"))
            want = self.entries[-1].get("num_logs", 0)
            v._wait(lambda: len(self.entries) - 1 >= want, timeout)
            if len(self.entries) - 1 < want:      # request the missing entries one by one
                for _i in range(2):
                    v.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                    if v._wait(lambda: len(self.entries) - 1 >= want, 3):
                        break
            v.mav.log_request_end_send(v.target_system, v.target_component)
            out = sorted((e for k, e in self.entries.items() if k >= 0 and e["size"]), key=lambda e: e["id"])
        return out

    # ------------------------------------------------------------------ download
    def start_download(self, log_id: int) -> LogJob:
        self._need()
        e = self.entries.get(log_id)
        if not e or not e["size"] or self._listed != (self.v.conn, self.v.target_system):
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
        recent = deque([(t0, 0)])             # what arrived in the last seconds: with gaps to fill the average says "1 s left" for 20 minutes
        try:
            conn = v.conn
            with self._lock:
                self._dl = d
                v.mav.log_request_data_send(v.target_system, v.target_component, job.log_id, 0, 0xFFFFFFFF)
                need = set(range(0, size, CHUNK))
                retries = received = 0
                end = (size - 1) // CHUNK * CHUNK          # last block of the running request: when it is here, the next gap is asked for at once
                while True:
                    v._wait(lambda e=end: e in d["got"] or self._cancel.is_set(), 0.25)
                    job.done = min(d["bytes"], size)
                    now = time.monotonic()
                    recent.append((now, job.done))
                    while now - recent[0][0] > RATE_S:
                        recent.popleft()
                    job.rate = (job.done - recent[0][1]) / max(now - recent[0][0], 0.01)
                    if self._cancel.is_set():
                        job.state = "cancelled"
                        return
                    if not v.connected or v.conn is not conn:
                        raise VehicleError(_("Link lost"))
                    if v.armed:
                        raise VehicleError(_("The vehicle was ARMED — download stopped"))
                    if len(d["got"]) >= len(need):
                        break
                    if d["bytes"] != received:
                        retries, received = 0, d["bytes"]
                    if end in d["got"] or time.monotonic() - d["last"] > 1.0:      # sent, or the stream stopped: request the first missing blocks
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
                        v.mav.log_request_data_send(v.target_system, v.target_component, job.log_id,
                                                         start, end - start + CHUNK)
                        d["last"] = time.monotonic()
                v.mav.log_request_end_send(v.target_system, v.target_component)
            name = f"{time.strftime('%Y%m%d-%H%M%S')}_log{job.log_id}.bin"
            path = LOG_DIR / name
            platform_files.write_private(path, bytes(d["buf"][:size]))
            job.done, job.rate = size, size / max(time.monotonic() - t0, 0.01)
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
                self._left, self._ended, self._heard = v.target_system, 0.0, time.monotonic()
                self._end()

    # ------------------------------------------------------------------ erase
    def erase_all(self) -> int:
        self._need()
        if self._dl:
            raise VehicleError(_("A log download is running"))
        v = self.v
        with self._lock:
            v.mav.log_erase_send(v.target_system, v.target_component)
        time.sleep(1.5)                 # the vehicle sends no confirmation: read the list again to verify
        left = self.list()
        # a vehicle that also logs while disarmed starts a new one at once
        return 0 if len(left) == 1 and v.params.get("LOG_DISARMED") else len(left)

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


# What the pilot should read after the flight. The log does not store how serious a message was, so it is recognised by its words.
NOTABLE = re.compile(r"""(?ix) \b( err(or)?s?\b | \w*fail\w* | fault | crash | bad\b | warn | lost\b | loss\b | emergency | low\b | critical | empty | full\b | imbalance
    | breach | corrupt | glitch | terminat | parachute | unhealthy | not\ (healthy|enough|connected|landed|calibrated|deployed) | inconsistent | variance | lane
    | primary\ changed | stopped\ aiding | forced\ reset | yaw\ reset | time(d\ )?out | over(load|current|heat|temp|speed) | high\ (temp|volt|vib) | hard\ landing
    | no\ (rc|terrain|gps|data|ekf) | uncommanded | vibration\ comp | abort | died | stuck | reject | unable | unavailable | trying | exceed | missing | cannot
    | blocked | out\ of\ range | poor | disabled | disconnect | anomaly | jamming | spoofing | incorrect | invalid | watchdog | wdg | threat | avoid | check\ compass )""")
RATE_S = 5.0
MAX_MESSAGES, MAX_ERRORS = 60, 40
# ERR: LogErrorSubsystem in AP_Logger.h. Code 0 is "resolved", except for a flight mode: there it is the number of the refused mode
SUBSYSTEMS = {
    1: N_("Main loop"), 2: N_("Radio"), 3: N_("Compass"), 5: N_("Radio failsafe"), 6: N_("Battery failsafe"), 8: N_("GCS failsafe"), 9: N_("Fence failsafe"),
    10: N_("Flight mode refused"), 11: "GPS", 12: N_("Crash check"), 13: N_("Flip"), 15: N_("Parachute"), 16: N_("EKF check"), 17: N_("EKF failsafe"),
    18: N_("Barometer"), 19: N_("Processor"), 20: N_("ADS-B failsafe"), 21: N_("Terrain data"), 22: N_("Navigation"), 23: N_("Terrain failsafe"),
    24: N_("EKF changed"), 25: N_("Loss of thrust"), 26: N_("Sensor failsafe"), 28: N_("Pilot input"), 29: N_("Vibration failsafe"),
    30: N_("Internal error"), 31: N_("Dead reckoning failsafe")}
MODE_REFUSED = 10


def _num(m, name: str) -> float | None:
    """ArduPilot logs NaN for what it does not know (Curr and CurrTot without a current sensor)."""
    v = getattr(m, name, None)
    return v if isinstance(v, (int, float)) and math.isfinite(v) else None


def _summary(r) -> dict:
    want = {"BARO", "CTUN", "BAT", "MODE", "ERR", "MSG", "VIBE", "GPS", "EV", "POS"}
    t_first = t_last = None
    max_alt = above_home = None
    batteries: dict[int, dict] = {}
    modes: list[str] = []
    errs: list[str] = []
    msgs: dict[str, int] = {}            # text -> how often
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
        elif k == "POS" and (alt := _num(m, "RelHomeAlt")) is not None:         # ArduPlane has no altitude in CTUN
            above_home = alt if above_home is None else max(above_home, alt)
        elif k == "BAT":
            b = batteries.setdefault(int(_num(m, "Inst") or 0), {"volt": None, "cur": None, "mah": None})       # each battery monitor writes its own
            volt, cur, mah = _num(m, "Volt"), _num(m, "Curr"), _num(m, "CurrTot")
            if volt is not None and volt > 1:
                b["volt"] = volt if b["volt"] is None else min(b["volt"], volt)
            if cur is not None:
                b["cur"] = cur if b["cur"] is None else max(b["cur"], cur)
            if mah is not None:
                b["mah"] = mah
        elif k == "MODE":
            name = r.flightmode if hasattr(r, "flightmode") else str(getattr(m, "Mode", "?"))
            if not modes or modes[-1] != name:
                modes.append(name)
        elif k == "ERR":
            if m.ECode or m.Subsys == MODE_REFUSED:
                errs.append(_("Subsystem {Subsys} code {ECode}", Subsys=m.Subsys, ECode=m.ECode) if m.Subsys not in SUBSYSTEMS else
                            _("{name} (subsystem {Subsys}, code {ECode})", name=_(SUBSYSTEMS[m.Subsys]), Subsys=m.Subsys, ECode=m.ECode))
        elif k == "MSG":
            text = str(getattr(m, "Message", ""))
            if vehicle is None and text.startswith(("ArduCopter", "ArduPlane", "ArduRover", "ArduSub")):
                vehicle = text
            if NOTABLE.search(text):
                msgs[text] = msgs.get(text, 0) + 1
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
    power = [{"n": i + 1, "min_voltage": None if b["volt"] is None else round(b["volt"], 2), "max_current": None if b["cur"] is None else round(b["cur"], 1),
              "used_mah": None if b["mah"] is None else round(b["mah"])} for i, b in sorted(batteries.items())]
    main = {k: v for k, v in (power or [{"min_voltage": None, "max_current": None, "used_mah": None}])[0].items() if k != "n"}
    texts = [t if c == 1 else f"{t} (× {c})" for t, c in msgs.items()]
    if len(texts) > MAX_MESSAGES:
        notes.append(_("{n} earlier messages are not shown", n=len(texts) - MAX_MESSAGES))
    if len(errs) > MAX_ERRORS:
        notes.append(_("{n} earlier error records are not shown", n=len(errs) - MAX_ERRORS))
    if max_alt is None:
        max_alt = above_home
    return {"duration_s": round(dur, 1), "max_alt_m": None if max_alt is None else round(max_alt, 1),
            **main, "batteries": power, "modes": modes[:40], "errors": errs[-MAX_ERRORS:],          # the last ones: a crash is at the end
            "messages": texts[-MAX_MESSAGES:], "vibe_max": [round(x, 1) for x in vibe], "clip": clip, "max_sats": max_sats,
            "vehicle": vehicle, "records": n, "notes": notes}


LOGS = Logs(VEHICLE)
