"""Telemetry recording (.tlog) and playback.

Format (Mission Planner, QGroundControl, MAVProxy): for every packet an unsigned 64-bit big-endian time in microseconds since
1970, followed by the raw MAVLink packet.
"""
from __future__ import annotations

import os
import queue
import re
import shutil
import struct
import threading
import time
from pathlib import Path

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402

from . import platform_files  # noqa: E402
from .i18n import _  # noqa: E402
from .settings import SETTINGS  # noqa: E402

M = mavutil.mavlink
TLOG_DIR = platform_files.LOG_DIR / "telemetry"
NAME_RE = re.compile(r"^\w[\w. +-]{0,80}\.tlog$", re.ASCII)
MIN_FREE_BYTES = 200 * 1024 ** 2
MAX_FILE_BYTES = 1024 ** 3


# ================================================================= recording
class Recorder:
    """Writes in its own thread: a slow or full disk never holds up the link."""

    def __init__(self) -> None:
        self._file = None
        self._q: queue.Queue | None = None
        self._thread: threading.Thread | None = None
        self.name: str | None = None
        self.error: str | None = None
        self.lost = 0

    def start(self) -> None:
        self.stop()
        self.error, self.name, self.lost = None, None, 0
        if not SETTINGS.get("record_telemetry"):
            return
        try:
            platform_files.private_dir(TLOG_DIR)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for n in range(1, 1000):
                path = TLOG_DIR / f"{stamp}_{n}.tlog"
                try:
                    fd = platform_files.create_private(path)
                    break
                except FileExistsError:
                    continue
            else:
                raise OSError("no free file name")
            self._file = os.fdopen(fd, "wb")
            self.name = path.name
        except OSError as e:
            self.error = str(e)
            return
        self._q = queue.Queue(maxsize=20000)
        self._thread = threading.Thread(target=self._run, args=(self._q, self._file), name="tlog-writer", daemon=True)
        self._thread.start()

    def put(self, packet: bytes) -> None:
        if self._file is None or self._q is None or not SETTINGS.get("record_telemetry"):
            return
        try:
            self._q.put_nowait(struct.pack(">Q", int(time.time() * 1e6)) + packet)
        except queue.Full:
            self.lost += 1

    def _run(self, q: queue.Queue, f) -> None:
        """The thread owns its file: if the disk stalls longer than stop() waits, it still finishes its own recording only."""
        checked = 0.0
        try:
            while (item := q.get()) is not None:
                f.write(item)
                if q.empty():
                    f.flush()
                if time.monotonic() - checked > 10:
                    checked = time.monotonic()
                    if shutil.disk_usage(TLOG_DIR).free < MIN_FREE_BYTES:
                        raise OSError("disk almost full")
        except (OSError, ValueError) as e:
            if self._file is f:
                self.error, self._file = str(e), None
        try:
            f.close()
        except OSError as e:
            if self._file is f:
                self.error = str(e)

    def stop(self) -> None:
        if self._thread:
            try:
                self._q.put(None, timeout=1)
            except queue.Full:                       # the disk is stalled: the end mark takes the place of the oldest packet
                try:
                    self._q.get_nowait()
                    self.lost += 1
                except queue.Empty:
                    pass
                self._q.put_nowait(None)
            self._thread.join(timeout=2)             # the thread closes the file
        self._file = self._q = self._thread = None

    def status(self) -> dict:
        return {"on": self._file is not None, "file": self.name, "error": self.error, "lost": self.lost}


RECORDER = Recorder()


# ================================================================= files
class TlogError(Exception):
    def __init__(self, msg: str, code: int = 422) -> None:
        super().__init__(msg)
        self.code = code


def listing(folder: Path, name_re: re.Pattern) -> list[dict]:
    """Regular files with a matching name; links and files that disappear meanwhile are left out."""
    out = []
    for p in folder.iterdir() if folder.is_dir() else ():
        try:
            if name_re.match(p.name) and not p.is_symlink() and p.is_file():
                st = p.stat()
                out.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    return out


def files() -> list[dict]:
    return sorted(listing(TLOG_DIR, NAME_RE), key=lambda x: x["mtime"], reverse=True)


def file_path(name: str) -> Path:
    if not NAME_RE.match(name) or platform_files.reserved_name(name):
        raise TlogError(_("Invalid file name"))
    p = TLOG_DIR / name
    if p.is_symlink() or not p.is_file():
        raise TlogError(_("File not found"), 404)
    return p


def _packet_at(data: bytes, i: int) -> tuple[int, int, int, int] | None:
    """(size, message id, system, component) if a whole packet with a correct checksum starts at i."""
    n = len(data)
    if i + 8 > n:
        return None
    if data[i] == 0xFD and i + 12 <= n:
        plen, head = data[i + 1], 10
        size = plen + 12 + (13 if data[i + 2] & 1 else 0)
        msg_id, sys_, comp = int.from_bytes(data[i + 7:i + 10], "little"), data[i + 5], data[i + 6]
    elif data[i] == 0xFE:
        plen, head = data[i + 1], 6
        size, msg_id, sys_, comp = plen + 8, data[i + 5], data[i + 3], data[i + 4]
    else:
        return None
    cls = M.mavlink_map.get(msg_id)
    if cls is None or i + size > n:
        return None
    crc = M.x25crc(data[i + 1:i + head + plen])
    crc.accumulate(struct.pack("B", cls.crc_extra))
    if crc.crc != int.from_bytes(data[i + head + plen:i + head + plen + 2], "little"):
        return None
    return size, msg_id, sys_, comp


MAX_GAP_S = 60.0


def index(data: bytes) -> list[tuple[float, int, int, int, int]]:
    """[(seconds from the start, offset of the packet, size, message id, system)]. Damaged parts are skipped; a clock that
    jumps backwards counts as standing still, and one that jumps forward (or a long time without a link) as MAX_GAP_S."""
    out: list[tuple[float, int, int, int, int]] = []
    i, t, prev, skipped = 0, 0.0, None, 0
    while i + 16 <= len(data):
        p = _packet_at(data, i + 8)
        if p is None:
            i += 1
            skipped += 1
            if not out and skipped > 100_000:      # this is not a telemetry log
                break
            continue
        usec = int.from_bytes(data[i:i + 8], "big")
        if prev is not None and usec > prev:
            t += min((usec - prev) / 1e6, MAX_GAP_S)
        prev = usec
        out.append((t, i + 8, p[0], p[1], p[2]))
        i += 8 + p[0]
    return out


# ================================================================= playback
class Replay:
    """Feeds recorded packets into the same state the flight screen shows. VEHICLE.conn stays None the whole time, so there is
    nothing a packet could be sent with."""

    SPEED = (0.5, 20.0)

    def __init__(self) -> None:
        self.clock = time.monotonic
        self.threaded = True
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._clear()

    def _clear(self) -> None:
        self.active = self.playing = self.ended = False
        self.name = None
        self._data = b""
        self._idx: list = []
        self._next = 0
        self.position = 0.0
        self.speed = 1.0
        self._last = 0.0
        self._start_us = 0

    @staticmethod
    def _reset_state(system: int = 0) -> None:
        from .adsb import TRAFFIC
        from .flight import FLIGHT
        from .vehicle import VEHICLE
        with VEHICLE._cv:
            VEHICLE.reset_state()
            VEHICLE.target_system = system
            FLIGHT.reset()
            TRAFFIC.clear()

    def open(self, name: str) -> None:
        from .vehicle import VEHICLE
        path = file_path(name)
        if VEHICLE.conn is not None:
            raise TlogError(_("Disconnect the vehicle before playing a recording"), 409)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                raise TlogError(_("The recording is too large"))
            data = path.read_bytes()
        except OSError as e:
            raise TlogError(_("The log could not be read: {e}", e=e.strerror or e)) from None
        idx = index(data)
        if not idx:
            raise TlogError(_("No telemetry found in this file"))
        self.stop()
        beats = [r[4] for r in idx if r[3] == M.MAVLINK_MSG_ID_HEARTBEAT and self._autopilot(data, r)]
        system = beats[0] if beats else idx[0][4]
        with self._lock:
            if VEHICLE.conn is not None:       # again: reading a large file takes long enough to connect meanwhile
                raise TlogError(_("Disconnect the vehicle before playing a recording"), 409)
            self._reset_state(system)
            self._system = system
            self._data, self._idx, self.name = data, idx, name
            self._start_us = int.from_bytes(data[idx[0][1] - 8:idx[0][1]], "big")
            self._last = self.clock()
            self.active = True
            self._apply_due()
        if self.threaded:
            self._thread = threading.Thread(target=self._run, name="replay", daemon=True)
            self._thread.start()

    @staticmethod
    def _autopilot(data: bytes, r: tuple) -> bool:
        head = 10 if data[r[1]] == 0xFD else 6
        return data[r[1] + head + 5] == M.MAV_AUTOPILOT_ARDUPILOTMEGA if r[2] > head + 5 else False

    def stop(self) -> None:
        with self._lock:
            was, th = self.active, self._thread
            self._clear()
            self._thread = None
        if th and th is not threading.current_thread():
            th.join(timeout=2)
        if was:
            self._reset_state()

    def _give_way(self) -> bool:
        """A link that was already being opened when the recording started: the vehicle wins. Its state is built again from the
        next packets, nothing recorded stays in it."""
        from .vehicle import VEHICLE
        if not self.active or VEHICLE.conn is None:
            return False
        self._clear()
        self._reset_state()
        return True

    def _need(self) -> None:
        if self._give_way() or not self.active:
            raise TlogError(_("No recording is open"), 409)

    # ------------------------------------------------------------------ controls
    def play(self) -> None:
        with self._lock:
            self._need()
            if self.ended:
                self.seek(0)
            self._last, self.playing = self.clock(), True

    def pause(self) -> None:
        with self._lock:
            self.playing = False

    def set_speed(self, v: float) -> None:
        if not self.SPEED[0] <= v <= self.SPEED[1]:
            raise TlogError(_("The speed must be between {lo:g} and {hi:g}", lo=self.SPEED[0], hi=self.SPEED[1]))
        with self._lock:
            self.speed = v

    def seek(self, position: float) -> None:
        """Rebuild the picture at that moment: the newest packet of each kind, and all recent texts/parameters/traffic."""
        with self._lock:
            self._need()
            position = min(max(0.0, position), self._idx[-1][0])
            self.position = position
            self._reset_state(self._system)
            end = next((i for i, r in enumerate(self._idx) if r[0] > position), len(self._idx))
            limit = {M.MAVLINK_MSG_ID_STATUSTEXT: 40, M.MAVLINK_MSG_ID_PARAM_VALUE: 4000, M.MAVLINK_MSG_ID_ADSB_VEHICLE: 400}
            count: dict[tuple, int] = {}
            pick = []
            for i in range(end - 1, -1, -1):
                key = (*self._idx[i][3:5], self._component(self._idx[i]))      # a gimbal must not hide the autopilot
                count[key] = count.get(key, 0) + 1
                if count[key] <= limit.get(key[0], 1):
                    pick.append(i)
            for i in reversed(pick):
                self._feed(self._idx[i])
            self._next, self.ended = end, False
            self._last = self.clock()

    # ------------------------------------------------------------------ time
    def tick(self) -> None:
        with self._lock:
            if not self.active or self._give_way():
                return
            now = self.clock()
            if self.playing:
                self.position += max(0.0, now - self._last) * self.speed
                self._apply_due()
                if self._next >= len(self._idx):
                    self.position, self.playing, self.ended = self._idx[-1][0], False, True
            self._last = now

    def _apply_due(self) -> None:
        while self._next < len(self._idx) and self._idx[self._next][0] <= self.position + 1e-9:
            self._feed(self._idx[self._next])
            self._next += 1

    def _component(self, r: tuple) -> int:
        return self._data[r[1] + (6 if self._data[r[1]] == 0xFD else 4)]

    def _feed(self, r: tuple) -> None:
        from .adsb import REMOVE_S
        from .vehicle import VEHICLE
        try:
            msg = M.MAVLink(None).decode(bytearray(self._data[r[1]:r[1] + r[2]]))
        except Exception:      # noqa: BLE001 — a packet we cannot decode is left out, playback goes on
            return
        msg._timestamp = self._start_us / 1e6 + r[0]
        if r[3] == M.MAVLINK_MSG_ID_ADSB_VEHICLE:      # after a jump an old report is not fresh traffic
            msg.tslc += max(0.0, self.position - r[0])
            if msg.tslc >= REMOVE_S:
                return
        VEHICLE._handle(msg)

    def _run(self) -> None:
        me = threading.current_thread()
        while self.active and self._thread in (me, None):
            self.tick()
            time.sleep(0.02)

    def silence(self) -> float:
        """Seconds since the last packet of the vehicle at this moment of the recording."""
        with self._lock:
            i = self._next - 1
            while i >= 0 and self._idx[i][4] != self._system:
                i -= 1
            return max(0.0, self.position - self._idx[i][0]) if i >= 0 else 0.0

    def status(self) -> dict | None:
        with self._lock:
            if not self.active:
                return None
            return {"active": True, "file": self.name, "playing": self.playing, "ended": self.ended,
                    "position": round(self.position, 2), "duration": round(self._idx[-1][0], 2), "speed": self.speed,
                    "records": len(self._idx), "time": self._start_us / 1e6 + self.position}


REPLAY = Replay()
