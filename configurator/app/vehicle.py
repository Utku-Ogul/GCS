"""Vehicle link over MAVLink: reading parameters, verified writing, rebooting.

Example connection addresses (pymavlink format):
    udpin:127.0.0.1:14551      SITL / mavlink-router output (while QGC uses 14550)
    tcp:127.0.0.1:5762         SITL second serial port
    /dev/ttyACM0, COM3         USB on Linux, on Windows (baud is given separately)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import struct
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402

from . import link, paramfile, platform_files, versions  # noqa: E402
from .i18n import _, start_thread  # noqa: E402
from .link import SOURCE_COMPONENT, SOURCE_SYSTEM  # noqa: E402, F401
from .telemetry import RECORDER, Recorder  # noqa: E402

_CTRL = {i: " " for i in range(32)} | {127: " "}


def clean_text(t) -> str:
    """Text from the vehicle: strip the NUL padding, turn control characters (including line ends) into spaces."""
    if isinstance(t, (bytes, bytearray)):
        t = bytes(t).decode("utf-8", "replace")
    return str(t).rstrip("\x00").translate(_CTRL).strip()


# MAVLink2 signing keys: outside the project, in a file readable only by the owner (vehicle sysid -> 32 byte hex)
SIGNING_FILE = Path(os.environ.get("GCS_SIGNING_FILE") or platform_files.CONFIG_DIR / "signing_keys.json")
SIK_RADIO = (ord("3"), ord("D"))      # fixed system and component ID of the SiK/RFD telemetry radios
UNSIGNED_OK = {mavutil.mavlink.MAVLINK_MSG_ID_RADIO_STATUS}   # a SiK telemetry radio cannot sign its own packets


def _read_signing_file() -> dict:
    try:
        data = json.loads(SIGNING_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_signing_file_lock = threading.RLock()


def _write_signing_file(keys: dict[str, str] | None = None, **extra) -> None:
    """Replaces the keys and/or the named extra entries ("_labels", "_pending", "_timestamp"); the others stay."""
    with _signing_file_lock:
        data = _read_signing_file()
        keys = load_signing_keys() if keys is None else keys
        data = {**keys, "_labels": {}, **{k: v for k, v in data.items() if k.startswith("_")}, **extra}
        platform_files.write_private(SIGNING_FILE, json.dumps(data))


def load_signing_keys() -> dict[str, str]:
    return {k: v for k, v in _read_signing_file().items() if isinstance(v, str) and not k.startswith("_")}


def load_labels() -> dict[str, str]:
    labels = _read_signing_file().get("_labels")
    return labels if isinstance(labels, dict) else {}


def save_signing_keys(keys: dict[str, str]) -> None:
    _write_signing_file(keys)


def load_pending() -> dict[str, str]:
    """Keys sent to a vehicle that never confirmed them. It may have taken them (link interrupted), so they are not thrown away."""
    pending = _read_signing_file().get("_pending")
    return pending if isinstance(pending, dict) else {}


def key_bytes(text) -> bytes | None:
    """The stored form of a key (64 hex digits); None if the entry is damaged."""
    return bytes.fromhex(text) if isinstance(text, str) and re.fullmatch(r"[0-9a-fA-F]{64}", text) else None


def set_label(system: int, label: str) -> None:
    """A name for the key ("Survey drone"), so several vehicles or users can be told apart."""
    _write_signing_file(_labels={**load_labels(), str(system): label})


def signing_timestamp(at_least: int = 0) -> int:
    """MAVLink signing timestamp: units of 10 µs since 1 January 2015. The vehicle ignores packets older than the last ones it has
    seen, so the value is stored with the keys and never goes back, even if the clock of this computer does."""
    with _signing_file_lock:
        last = _read_signing_file().get("_timestamp")
        last = last if type(last) is int and 0 <= last < 2 ** 48 else 0
        now = max(int((max(time.time(), 1420070400) - 1420070400) * 100_000), last, at_least)
        if now > last:
            try:
                _write_signing_file(_timestamp=now)
            except OSError:      # still good for this session
                pass
        return now


def verify_before_timestamp(mav) -> None:
    """pymavlink stores the timestamp of a packet before it checks the signature. One forged packet with a timestamp in the future,
    sent without knowing the key, would make it refuse everything the real vehicle sends afterwards as "old"."""
    check = getattr(mav, "check_signature", None)
    if check is None or getattr(check, "verifies_first", False):
        return

    def checked(msgbuf, system, component) -> bool:
        key = mav.signing.secret_key
        good = hashlib.sha256(bytes(key) + bytes(msgbuf[:-6])).digest()[:6]
        return hmac.compare_digest(good, bytes(msgbuf[-6:])) and check(msgbuf, system, component)
    checked.verifies_first = True
    mav.check_signature = checked


def packet_signed(msg) -> bool:
    """Works without a key: the 'signed' flag in the MAVLink2 header."""
    buf = getattr(msg, "_msgbuf", None)
    return bool(getattr(msg, "_signed", False)) or bool(buf and len(buf) > 2 and buf[0] == 0xFD and buf[2] & 0x01)


BACKUP_DIR = platform_files.DATA_DIR / "backups"

# "Switch" parameters that make their sub-parameters visible when written first
ENABLERS = ("BATT_MONITOR", "CAN_P1_DRIVER", "CAN_D1_PROTOCOL", "INS_HNTCH_ENABLE",
            "RNGFND1_TYPE", "GPS1_TYPE", "GPS_TYPE", "FENCE_ENABLE", "FRAME_CLASS")


def _f32(v: float) -> float:
    try:
        return struct.unpack("f", struct.pack("f", float(v)))[0]
    except OverflowError:
        return math.copysign(math.inf, v)


def same_value(a: float, b: float) -> bool:
    a, b = _f32(a), _f32(b)
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    if a.is_integer() and b.is_integer():      # bit masks and device numbers: every unit counts
        return a == b
    return abs(a - b) <= max(1e-6, abs(b) * 1e-6)


LINK_LOST_S = 5              # without a heartbeat
SYSTEM_ID = ("MAV_SYSID", "SYSID_THISMAV")          # from 4.7 on; before
INT_TYPES = frozenset(range(mavutil.mavlink.MAV_PARAM_TYPE_UINT8, mavutil.mavlink.MAV_PARAM_TYPE_INT64 + 1))


PARAM_BATCH = 40             # ArduPilot remembers 20 single requests at a time (GCS_Param.cpp) and answers them while more arrive
PLANE_TYPES = (1, 19, 20, 21, 22, 23, 24, 25)          # fixed wing and VTOL
PLANE_PARAM = "Q_ENABLE"                               # ArduPlane has it on every vehicle, ArduCopter never
PARAM_TRIES = 5              # rounds without anything new


class VehicleError(RuntimeError):
    pass


@dataclass
class WriteJob:
    id: str
    total: int
    state: str = "running"          # running | done | failed
    phase: str = field(default_factory=lambda: _("starting"))
    done: int = 0
    results: list[dict] = field(default_factory=list)
    backup: str | None = None
    reboot_needed: bool = False
    error: str | None = None
    kept: list[dict] = field(default_factory=list)      # not written on purpose (simulator), with the reason

    def as_dict(self) -> dict:
        """For the browser: the backup as a file name (/api/vehicle/backups/<name>), not as a path of this computer."""
        return {**self.__dict__, "backup": Path(self.backup).name if self.backup else None}


class Vehicle:
    def __init__(self) -> None:
        self.conn = None
        self.url: str | None = None
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._cv = threading.Condition()
        self._op_lock = threading.Lock()      # one parameter operation at a time
        self._connect_lock = threading.RLock()     # one connection attempt at a time
        self._growing = False                 # _read_grown is at work
        self._attempt = 0                     # number of the latest connect/disconnect: an older attempt gives up
        self.reset_state()
        self.jobs: dict[str, WriteJob] = {}
        self.hooks: list = []
        self.before_close: list = []          # called without arguments while the link still works, before it is closed on purpose
        self.reboot_hooks: list = []          # called without arguments when we reboot the vehicle: forget what a restart makes untrue
        self.recorder = Recorder()
        self.always_heartbeat = False         # for scripts/tests without an operator (off by default)

    # ------------------------------------------------------------------ status
    def reset_state(self) -> None:
        self.target_system = 0
        self.target_component = 0
        self.last_heartbeat = 0.0
        self.armed = False
        self.armed_since = 0.0
        self.vehicle_type = None
        self._plane = False               # it is ArduPlane, whatever its heartbeat says
        self._who = False                 # the link was interrupted: ask again which vehicle this is
        self._params_at = 0.0             # when the parameter list was complete
        self.params_known = False         # it was complete once: only parameters that became visible since then may be missing
        self._written_at = 0.0
        self.fw_version: str | None = None
        self.params: dict[str, float] = {}
        self.param_types: dict[str, int] = {}
        self.param_indexes: set[int] = set()
        self.param_count = 0
        self.params_loading = False
        self.param_seq: dict[str, int] = {}
        self._seq = 0
        self.statustext: list[str] = []
        self.other_gcs: dict[int, float] = {}      # other GCSs seen on the link (sysid -> last seen)
        self.other_vehicles: dict[int, float] = {}
        self.signing_active = False                  # we sign outgoing packets and reject unsigned ones
        self.vehicle_signed = False                  # was the vehicle's last heartbeat signed
        self.signing_key_stored = False
        self.signing_label = ""
        self._unsigned_at = self._bad_at = float("-inf")      # when a heartbeat was refused because it was not signed / the wrong key
        self._bad_count = 0

    @property
    def connected(self) -> bool:
        return self.conn is not None and time.monotonic() - self.last_heartbeat < LINK_LOST_S

    @property
    def mav(self):
        """For sending. The link can be closed at any moment by another request."""
        conn = self.conn
        if conn is None:
            raise VehicleError(_("Vehicle not connected"))
        return conn.mav

    def link_age(self) -> float | None:
        """Time since the last heartbeat from the vehicle (monotonic clock; not affected by system clock jumps)."""
        return None if not self.last_heartbeat else round(time.monotonic() - self.last_heartbeat, 2)

    def other_gcs_ids(self) -> list[int]:
        now = time.monotonic()
        return sorted(k for k, t in self.other_gcs.items() if now - t < 10)

    def other_vehicle_ids(self) -> list[int]:
        """More autopilots on this link (radio network, router): only the one that answered first is controlled."""
        now = time.monotonic()
        return sorted(k for k, t in self.other_vehicles.items() if now - t < 10)

    def status(self) -> dict:
        return {
            "url": self.url,
            "link_open": self.conn is not None,
            "connected": self.connected,
            "armed": self.armed,
            "system_id": self.target_system,
            "firmware": self.fw_version,
            "autopilot": versions.FIRMWARE[self.kind],
            "metadata_version": versions.closest_version(self.fw_version) if self.fw_version else None,
            "param_count": self.param_count,
            "params_received": len(self.params),
            "params_loading": self.params_loading,
            "messages": self.statustext[-15:],
            "signing": self.signing_status(),
        }

    # ------------------------------------------------------------- MAVLink2 signing
    def signing_status(self) -> dict:
        sig = getattr(getattr(self.conn, "mav", None), "signing", None)
        return {
            "key_stored": self.signing_key_stored,
            "label": self.signing_label,
            "active": self.signing_active,
            "vehicle_signed": self.vehicle_signed,
            "rejected": getattr(sig, "reject_count", 0) if self.signing_active else 0,
            "bad_signatures": getattr(sig, "badsig_count", 0) if self.signing_active else 0,
            "mismatch": self._mismatch(),
        }

    def _mismatch(self) -> str | None:
        """Nothing valid arrives, but something does: not signed, or signed with another key."""
        if not self.signing_active or self.connected or time.monotonic() - max(self._unsigned_at, self._bad_at) >= 3:
            return None
        return "unsigned" if self._unsigned_at > self._bad_at else "key"

    def link_stats(self) -> dict | None:
        """Counters of the UDP protection (None on serial/TCP links)."""
        stats = getattr(self.conn, "stats", None)
        return stats() if stats else None

    def _allow_unsigned(self, mav, msg_id: int) -> bool:
        """Asked for every packet without a valid signature: with none at all, or (counted before) with a wrong one."""
        if mav.signing.badsig_count != self._bad_count:
            self._bad_count, self._bad_at = mav.signing.badsig_count, time.monotonic()
        elif msg_id == mavutil.mavlink.MAVLINK_MSG_ID_HEARTBEAT:
            self._unsigned_at = time.monotonic()
        return msg_id in UNSIGNED_OK

    def _setup_signing(self, key: bytes, **kw) -> None:
        self.conn.setup_signing(key, **kw)
        verify_before_timestamp(self.conn.mav)

    def _apply_signing(self) -> None:
        """If a key is stored for this vehicle: sign outgoing packets and reject unsigned incoming ones."""
        entry = load_signing_keys().get(str(self.target_system))
        key = key_bytes(entry)
        self.signing_key_stored = bool(key)
        if entry and not key:
            self.statustext.append(_("The stored signing key of this vehicle is damaged and is not used: enter it again"))
        self.signing_label = load_labels().get(str(self.target_system), "")
        if key and self.conn:
            self._setup_signing(key, sign_outgoing=True,
                                    allow_unsigned_callback=self._allow_unsigned,
                                    initial_timestamp=signing_timestamp())
            self.signing_active = True
            if not self.vehicle_signed and hasattr(self.conn, "release_lock"):
                self.conn.release_lock()         # the sender we locked onto did not sign: let the real vehicle take the lock

    def _check_key(self, mine: int, timeout: float = 4.0) -> None:
        """The stored key belongs to a system ID, and every autopilot has ID 1 at first. If this is another vehicle, everything it
        sends is refused: say so instead of waiting for parameters that cannot arrive."""
        sig = getattr(self.conn.mav, "signing", None)
        if sig is None or self._wait(lambda: sig.goodsig_count > 0 or self._attempt != mine, timeout) or not self.signing_active:
            return
        system, unsigned = self.target_system, self._unsigned_at > self._bad_at
        self._close()
        raise VehicleError(
            _("A signing key is stored for the vehicle ID {n}, but this vehicle does not sign. If it is another vehicle or signing was turned "
              "off on it, remove the stored key under Settings > Security. If not, somebody may be imitating your vehicle", n=system) if unsigned else
            _("The signing key stored for the vehicle ID {n} does not fit this vehicle. Remove it under Settings > Security, connect again and "
              "enter the right key", n=system))

    def stored_keys(self) -> list[dict]:
        labels = load_labels()
        return [{"system": int(k), "label": labels.get(k, "")} for k in sorted(load_signing_keys(), key=lambda k: k.zfill(3)) if k.isdigit()]

    def forget_key(self, system: int) -> None:
        """Deletes the key on this computer only."""
        mine = self.conn is not None and system == self.target_system
        if mine and self.signing_active and self.connected:
            raise VehicleError(_("The connected vehicle uses this key: turn signing off instead"))
        keys, pending, labels = load_signing_keys(), load_pending(), load_labels()
        for d in (keys, pending, labels):
            d.pop(str(system), None)
        try:
            _write_signing_file(keys, _pending=pending, _labels=labels)
        except OSError as e:
            raise VehicleError(_("The signing key could not be deleted: {e}", e=e)) from None
        if mine:
            if self.signing_active:
                self.conn.disable_signing()
            self.signing_active = self.signing_key_stored = False
            self.signing_label = ""

    def _store_key(self, key: bytes) -> None:
        """The vehicle uses this key."""
        system, pending = str(self.target_system), load_pending()
        pending.pop(system, None)
        try:
            _write_signing_file({**load_signing_keys(), system: key.hex()}, _pending=pending)
        except OSError as e:
            raise VehicleError(_("The signing key could not be saved: {e}", e=e)) from None

    def _adopt_pending(self) -> bool:
        """The vehicle signs, and a key it never confirmed is stored: it may have taken that one after all."""
        key = key_bytes(load_pending().get(str(self.target_system))) if self.vehicle_signed else None
        try:
            return bool(key and hasattr(self.conn, "setup_signing") and self._adopt_key(key))
        except VehicleError:
            return False

    def _adopt_key(self, key: bytes, timeout: float = 2.0) -> bool:
        """The vehicle already signs (set up on another computer): is this its key? Nothing is sent."""
        self._setup_signing(key, sign_outgoing=True, allow_unsigned_callback=self._allow_unsigned,
                                initial_timestamp=signing_timestamp())
        sig = self.conn.mav.signing
        before = sig.goodsig_count                   # an earlier key of this connection may have been right as well
        if self._wait(lambda: sig.goodsig_count > before, timeout):
            try:
                self._store_key(key)
            except VehicleError:
                self.conn.disable_signing()
                raise
            self.signing_key_stored = self.signing_active = True
            return True
        self.conn.disable_signing()
        return False

    def enable_signing(self, key: bytes | None = None, timeout: float = 6.0) -> None:
        """Takes a key (default: a new random one), sends it to the vehicle with SETUP_SIGNING, enables it locally and verifies that signed packets arrive.
        ArduPilot accepts the key only over a secure channel (USB / an already signed link)."""
        if not self.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.armed:
            raise VehicleError(_("The vehicle is ARMED: signing can only be set up on the ground"))
        if not hasattr(self.conn, "setup_signing"):
            raise VehicleError(_("This connection type does not support MAVLink2 signing"))
        key = key or secrets.token_bytes(32)
        if self.vehicle_signed and not self.signing_active and self._adopt_key(key):
            return
        ts = signing_timestamp(self.conn.mav.signing.timestamp)
        old = str(self.target_system) in load_signing_keys()
        try:                                         # first the disk, then the vehicle: nobody else knows a random key
            _write_signing_file(_pending={**load_pending(), str(self.target_system): key.hex()})
        except OSError as e:
            raise VehicleError(_("The signing key could not be saved: {e}", e=e)) from None
        self.conn.mav.setup_signing_send(self.target_system, self.target_component, key, ts)
        self._setup_signing(key, sign_outgoing=True, allow_unsigned_callback=self._allow_unsigned,
                                initial_timestamp=ts + 1)
        self.signing_active = True
        with self._cv:
            self.vehicle_signed = False
        if not self._wait(lambda: self.vehicle_signed and self.conn.mav.signing.goodsig_count > 0, timeout):
            # the vehicle did not take the key: go on as before, so we do not lock ourselves out. The new key stays "pending".
            self.conn.disable_signing()
            self.signing_active = False
            if old:
                self._apply_signing()
            raise VehicleError(_("The vehicle did not send a signed packet — it did not accept the key. Do the first setup "
                                 "over USB."))
        self._store_key(key)
        self.signing_key_stored = True

    def disable_signing(self, timeout: float = 6.0) -> None:
        """Resets the key on the vehicle (an all-zero key = signing off), then deletes the local key."""
        if not self.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.armed:
            raise VehicleError(_("The vehicle is ARMED: signing can only be changed on the ground"))
        if not hasattr(self.conn, "setup_signing"):
            raise VehicleError(_("This connection type does not support MAVLink2 signing"))
        sig = self.conn.mav.signing
        sig.allow_unsigned_callback = lambda mav, msg_id: True    # keep the link up when the vehicle stops signing
        self.conn.mav.setup_signing_send(self.target_system, self.target_component, bytes(32), 0)   # this one is sent signed
        ok = self._wait(lambda: not self.vehicle_signed, timeout)
        if not ok:
            sig.allow_unsigned_callback = self._allow_unsigned
            raise VehicleError(_("The vehicle did not turn signing off — the local key is kept"))
        self.conn.disable_signing()
        self.signing_active = False
        keys = load_signing_keys()
        keys.pop(str(self.target_system), None)
        pending = load_pending()
        pending.pop(str(self.target_system), None)
        _write_signing_file(keys, _pending=pending)
        self.signing_key_stored = False

    # ------------------------------------------------------------- connection
    def _new_attempt(self, wanted=None) -> int:
        with self._cv:
            if wanted is not None and not wanted():
                raise VehicleError(_("The connection was closed or changed meanwhile, stopped"))
            self._attempt += 1
            self._cv.notify_all()
            return self._attempt

    def connect(self, url: str, baud: int = 115200, timeout: float = 10.0, wanted=None, forget=None):
        """The latest request counts: a newer connect or a disconnect ends this one. wanted(): asked before anything is closed.
        forget(): called between the old and the new link, so nothing of the old vehicle is left."""
        mine = self._new_attempt(wanted)
        with self._connect_lock:
            self._check_attempt(mine)
            self._close()
            self.reset_state()
            if forget:
                forget()
            self._connect(url, baud, timeout, mine)
            return self.conn

    def _check_attempt(self, mine: int) -> None:
        if self._attempt != mine:
            raise VehicleError(_("The connection was closed or changed meanwhile, stopped"))

    def _connect(self, url: str, baud: int, timeout: float, mine: int) -> None:
        self.url = url
        try:
            self.conn = link.open_link(url, baud)
        except link.LinkRefused as e:
            raise VehicleError(str(e)) from None
        # packets are sent from the heartbeat thread and from requests: one at a time (sequence number, signing time)
        send, lock = self.conn.mav.send, threading.Lock()

        def locked_send(*a, **kw):
            with lock:
                return send(*a, **kw)
        self.conn.mav.send = locked_send
        self.recorder.start()
        self._stop = threading.Event()        # one per connection: a reader that is slow to end must not go on with the next link
        self._beat = threading.Thread(target=self._heartbeat_loop, args=(self.conn, self._stop), name="mavlink-heartbeat", daemon=True)
        self._beat.start()
        self._reader = threading.Thread(target=self._read_loop, args=(self.conn, self._stop), name="mavlink-reader", daemon=True)
        self._reader.start()
        found = self._wait(lambda: self.target_system != 0 or self._attempt != mine, timeout)
        if self._attempt != mine:
            self._close()
            self._check_attempt(mine)
        if not found:
            self._close()
            if self.local_only_hint(url):
                raise VehicleError(_("{url}: no autopilot heartbeat within {timeout:.0f} s. Only packets from this computer are accepted; for a "
                                     "vehicle on the network turn off \"Only this computer\" in Settings > Security", url=url, timeout=timeout))
            raise VehicleError(_("{url}: no autopilot heartbeat within {timeout:.0f} s", url=url, timeout=timeout))
        if not self._adopt_pending():
            self._apply_signing()
            if self.signing_active:
                self._check_key(mine)
        self._request_version()
        if self._attempt != mine:
            self._close()
            self._check_attempt(mine)

    @staticmethod
    def local_only_hint(url: str) -> bool:
        from .settings import SETTINGS
        return url.startswith(("udpin:", "udp:")) and SETTINGS.get("local_only")

    def disconnect(self) -> None:
        self._new_attempt()
        if threading.current_thread() is self._reader:       # it holds the lock that a running connect() waits for
            return self._close()
        with self._connect_lock:
            self._close()

    def _close(self) -> None:
        if self.conn is not None:
            for hook in self.before_close:
                hook()
        self._stop.set()
        if self._reader and self._reader is not threading.current_thread():
            self._reader.join(timeout=2)
        if self.conn:
            ts = getattr(getattr(getattr(self.conn, "mav", None), "signing", None), "timestamp", None)
            if self.signing_active and type(ts) is int:
                signing_timestamp(ts)                # where the next connection continues
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = None
        self._reader = None
        self.recorder.stop()

    def _wait(self, predicate, timeout: float) -> bool:
        end = time.monotonic() + timeout
        with self._cv:
            while not predicate():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(left)
        return True

    def _heartbeat_loop(self, conn, stop=None) -> None:
        """GCS heartbeat once per second, in its own thread so that incoming traffic cannot delay it. It is sent only while an
        operator screen is watching: if the browser closes or the network drops it stops, and the GCS failsafe on the vehicle
        (FS_GCS_ENABLE) can act."""
        from .safety import PRESENCE
        stop = stop or self._stop
        while True:
            if PRESENCE.active() or self.always_heartbeat:
                try:
                    conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS, mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                    if self._who:
                        self._ask_version(conn)
                except Exception:      # noqa: BLE001,S110 — a broken link is reported by the reader
                    pass
                pause = 1.0
            else:
                pause = 0.1
            if stop.wait(pause) or self.conn is not conn:
                return

    def _read_loop(self, conn, stop) -> None:
        while not stop.is_set():
            try:
                msg = conn.recv_match(blocking=True, timeout=0.3)
            except Exception:
                stop.wait(0.2)
                continue
            if stop.is_set():
                return
            if msg is None or msg.get_type() == "BAD_DATA":
                continue
            self.recorder.put(bytes(msg.get_msgbuf()))
            self._handle(msg)

    def _handle(self, msg) -> None:
        t = msg.get_type()
        src, comp = msg.get_srcSystem(), msg.get_srcComponent()
        # gimbals, cameras and companion computers use the system ID of the vehicle as well (component 0: not known yet)
        autopilot = src == self.target_system and self.target_component in (0, comp)
        radio = t == "RADIO_STATUS" and self.target_system and (src, comp) == SIK_RADIO
        with self._cv:
            if t == "HEARTBEAT":
                if msg.type == mavutil.mavlink.MAV_TYPE_GCS and (src, comp) != (SOURCE_SYSTEM, SOURCE_COMPONENT):
                    self.other_gcs[src] = time.monotonic()
                if not link.from_autopilot(msg) or (src == self.target_system and not autopilot):
                    return
                if self.target_system in (0, src):
                    self._who |= bool(self.last_heartbeat) and time.monotonic() - self.last_heartbeat > 5
                    self.target_system = src
                    self.target_component = comp
                    self.last_heartbeat = time.monotonic()
                    self.vehicle_signed = packet_signed(msg)
                    was = self.armed
                    self.armed = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                    if self.armed and not was:
                        self.armed_since = time.monotonic()
                    if self.vehicle_type not in (None, msg.type):          # perhaps another vehicle
                        self._plane = False
                    self.vehicle_type = msg.type
                else:
                    self.other_vehicles[src] = time.monotonic()
            elif src != self.target_system and not radio:
                return
            elif t in ("PARAM_VALUE", "AUTOPILOT_VERSION") and not autopilot:
                return
            elif t == "PARAM_VALUE":
                name = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
                self.params[name] = float(msg.param_value)
                self.param_types[name] = msg.param_type
                self._plane |= name == PLANE_PARAM
                self.param_count = msg.param_count
                if msg.param_index != 65535:
                    self.param_indexes.add(msg.param_index)
                self._seq += 1
                self.param_seq[name] = self._seq
                if self.params_known and not self.params_loading and not self._growing and self.param_count > len(self.params):
                    self._growing = True
                    start_thread(self._read_grown, self.conn)
            elif t == "AUTOPILOT_VERSION":
                self._who = False
                v = msg.flight_sw_version
                self._set_version(f"{(v >> 24) & 0xFF}.{(v >> 16) & 0xFF}.{(v >> 8) & 0xFF}")
            elif t == "STATUSTEXT":
                text = clean_text(msg.text)
                self.statustext.append(text)
                del self.statustext[:-100]
                self._plane |= text.startswith("ArduPlane V")
                if not self.fw_version and text.startswith(("ArduCopter V", "ArduPlane V")):
                    self._set_version(text.split()[1].lstrip("V"))
            if src == self.target_system or radio:
                for hook in self.hooks:
                    try:
                        hook(msg)
                    except Exception:   # a telemetry parsing error must not drop the link
                        pass
            self._cv.notify_all()

    def _set_version(self, text: str) -> None:
        if versions.known(text):
            self.fw_version = text

    def _ask_version(self, conn) -> None:
        conn.mav.command_long_send(
            self.target_system, self.target_component,
            mavutil.mavlink.MAV_CMD_REQUEST_MESSAGE, 0,
            mavutil.mavlink.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0)

    def _request_version(self) -> None:
        self._ask_version(self.conn)
        self.conn.mav.param_request_read_send(self.target_system, self.target_component, PLANE_PARAM.encode(), -1)      # the whole list takes a while
        mine = self._attempt
        self._wait(lambda: self.fw_version is not None or self._attempt != mine, 3)

    def _same_link(self, conn) -> None:
        """A long operation belongs to one connection: it must not go on with the next vehicle."""
        if conn is None or self.conn is not conn:
            raise VehicleError(_("The connection was closed or changed meanwhile, stopped"))

    @contextmanager
    def exclusive(self, timeout: float = 10.0):
        """One transfer (parameters, mission) at a time, all of it on one connection. Requests do not pile up behind a slow one: they
        would use up the threads of the server, and then RTL has to wait as well."""
        conn = self.conn
        if not self._op_lock.acquire(timeout=timeout):
            raise VehicleError(_("Another transfer with the vehicle is still running, try again in a moment"))
        try:
            self._same_link(conn)
            yield conn
        finally:
            self._op_lock.release()

    def _require(self, allow_armed: bool = False) -> None:
        if not self.connected:
            raise VehicleError(_("Vehicle not connected"))
        if self.armed and not allow_armed:
            raise VehicleError(_("The vehicle is ARMED: writing parameters and rebooting are blocked"))

    # ------------------------------------------------------------ parameters
    def _all_params(self) -> bool:
        return self.param_count > 0 and self.param_indexes.issuperset(range(self.param_count))

    def fetch_params(self, timeout: float = 300.0, keep: bool = False) -> int:
        """Reads the whole list. What a bad radio link lost is asked for again as long as anything new arrives: arming waits for it.
        keep: the known values stay in use meanwhile."""
        self._require(allow_armed=True)
        with self.exclusive() as conn:
            with self._cv:
                before_all = self._seq
                if not keep:
                    self.params_known = False
                    self.params.clear()
                    self.param_types.clear()
                self.param_indexes.clear()
                self.param_count = 0
                self.params_loading = True
            try:
                conn.mav.param_request_list_send(self.target_system, self.target_component)
                end, idle, have = time.monotonic() + timeout, 0, 0
                while True:
                    # Wait until the stream stops (no new message for 1.5 s). Not longer than needed: another ground station that
                    # reads parameters on the same link keeps it going, and arming waits for the end
                    while time.monotonic() < end and not self._all_params():
                        before = self._seq
                        if not self._wait(lambda b=before: self._seq != b or self.conn is not conn, 1.5):
                            break
                        self._same_link(conn)
                    self._same_link(conn)
                    if self._all_params():
                        for n in [n for n in self.params if self.param_seq.get(n, 0) <= before_all]:       # a group was switched off
                            del self.params[n]
                        self._params_at, self._plane, self.params_known = time.monotonic(), PLANE_PARAM in self.params, True
                        return len(self.params)
                    idle = 0 if len(self.param_indexes) > have else idle + 1
                    have = len(self.param_indexes)
                    if idle >= PARAM_TRIES or time.monotonic() >= end:
                        raise VehicleError(_("The parameter list arrived incomplete ({params}/{param_count})", params=len(self.params), param_count=self.param_count))
                    if not self.param_count:
                        conn.mav.param_request_list_send(self.target_system, self.target_component)
                    for i in [i for i in range(self.param_count) if i not in self.param_indexes][:PARAM_BATCH]:
                        conn.mav.param_request_read_send(self.target_system, self.target_component, b"", i)
            finally:
                self.params_loading = False

    def _check_exact(self, name: str, value: float) -> None:
        """Parameters travel as float32. A value that would arrive as another one is refused before anything is sent."""
        integer = self.param_types.get(name) in INT_TYPES
        if integer and math.isfinite(value) and not float(value).is_integer():
            raise VehicleError(_("{name}: only whole numbers are possible, nothing was sent", name=name))
        whole = integer and float(value).is_integer()
        if not math.isfinite(_f32(value)) or (whole and _f32(value) != value):
            raise VehicleError(_("{name}: the value {v} cannot be transferred exactly, nothing was sent", name=name, v=value))

    def set_param(self, name: str, value: float, retries: int = 3, timeout: float = 1.5) -> float:
        """Writes the parameter and verifies it against the value the vehicle reports. Returns the verified value."""
        ptype = self.param_types.get(name, mavutil.mavlink.MAV_PARAM_TYPE_REAL32)
        self._check_exact(name, value)
        conn = self.conn
        if name in SYSTEM_ID and int(value) in self.other_vehicle_ids():
            raise VehicleError(_("Another vehicle on this link has the ID {n} already", n=int(value)))
        for _i in range(retries):
            self._same_link(conn)
            seq0 = self.param_seq.get(name, 0)
            self._written_at = time.monotonic()
            conn.mav.param_set_send(self.target_system, self.target_component,
                                         name.encode(), float(value), ptype)
            if name in SYSTEM_ID and int(value) != self.target_system:
                if self._wait(lambda: int(value) in self.other_vehicle_ids(), 2 * timeout):          # it answers with the new ID already
                    return self._renumbered(name, int(value))
                continue
            if self._wait(lambda: self.param_seq.get(name, 0) != seq0, timeout):
                self._same_link(conn)
                got = self.params[name]
                if same_value(got, value):
                    return got
                # ArduPilot rejected/rounded the value: retrying makes no sense
                raise VehicleError(_("{name}: wrote {v:g}, the vehicle returned {got:g}", name=name, v=value, got=got))
        raise VehicleError(_("{name}: no confirmation from the vehicle", name=name))

    def _renumbered(self, name: str, system: int) -> float:
        """The connected vehicle has a new system ID: follow it, with its signing key."""
        keys, old = load_signing_keys(), str(self.target_system)
        if self.signing_active and old in keys:
            save_signing_keys({**keys, str(system): keys[old]})
            set_label(system, load_labels().get(old, ""))
        with self._cv:
            self.other_vehicles.pop(system, None)
            self.target_system, self.last_heartbeat = system, time.monotonic()
            self.params[name] = float(system)
            if hasattr(self.conn, "_system"):
                self.conn._system = system
        return float(system)

    def reboot(self, send=None) -> None:
        """send(): sends the command and raises if the vehicle does not accept it."""
        self._require()
        if send:
            send()
        else:
            self.conn.mav.command_long_send(
                self.target_system, self.target_component,
                mavutil.mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, 0, 1, 0, 0, 0, 0, 0, 0)
        with self._cv:
            self.params.clear()
            self.param_count = 0
            self.params_known = False
            self.last_heartbeat = 0  # "not connected" until the heartbeat returns
            for hook in self.reboot_hooks:
                try:
                    hook()
                except Exception:      # noqa: BLE001,S110 - the reboot command is already on its way
                    pass
        start_thread(self._read_after_reboot, self.conn)

    def read_again(self, booted: float = math.inf) -> None:
        """The vehicle restarted by itself, or another one with the same ID took its place: limits and failsafes may be different now.
        Called by the reader. booted: list read after this moment are good."""
        if self.conn is None or self.armed or self.params_loading or self._params_at > booted:
            return
        self.params.clear()
        self.param_count = 0
        self.params_known = False
        start_thread(self._read_after_reboot, self.conn)

    def _read_grown(self, conn, settle: float = 2.0) -> None:
        """Switching on a group (BATT2_MONITOR, RNGFND1_TYPE...) makes the vehicle show more parameters. They are read once the writing
        is over, and not in flight: commands wait while a list is being read."""
        try:
            while self.conn is conn and self.params_known and self.param_count > len(self.params):
                if self.armed or not self.connected or time.monotonic() - self._written_at < settle:
                    time.sleep(0.5)
                    continue
                try:
                    self.fetch_params(keep=True)
                except (VehicleError, OSError, AttributeError):
                    time.sleep(settle)
        finally:
            self._growing = False

    def _read_after_reboot(self, conn, settle: float = 3.0, timeout: float = 90.0) -> None:
        """Arming and takeoff wait for the complete parameter list, so read it again whichever screen asked for the reboot."""
        end = time.monotonic() + timeout
        while self.conn is conn and time.monotonic() < end:
            time.sleep(settle)                 # heartbeats sent just before the reboot do not count
            if self.conn is not conn or not self.connected or self.params_loading:
                continue
            if self.param_count and len(self.params) >= self.param_count:
                return
            try:
                self.fetch_params()
            except (VehicleError, OSError, AttributeError):       # still booting, or the link was closed meanwhile
                continue

    def backup(self) -> Path:
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}_sys{self.target_system}"
        path, n = BACKUP_DIR / f"{stem}.param", 1
        while path.exists():                 # a second backup within the same second
            n += 1
            path = BACKUP_DIR / f"{stem}_{n}.param"
        header = f"Backup: system {self.target_system}, {versions.FIRMWARE[self.kind]} {self.fw_version or '?'}"
        platform_files.write_private(path, paramfile.dumps(self.params, header))     # readable only by the owner
        return path

    # ------------------------------------------------------------ bulk write
    @property
    def kind(self) -> str:
        """"plane" for ArduPlane (fixed wing and VTOL types), else "copter". With Q_MAV_TYPE a QuadPlane reports itself as a multicopter:
        its modes have other numbers, and "RTL" switched it to FBWB."""
        return "plane" if self._plane or self.vehicle_type in PLANE_TYPES else "copter"

    @property
    def vtol(self) -> bool:
        """It hovers and flies like an aeroplane."""
        return self.kind == "plane" and (self.vehicle_type not in (None, 1) or self.params.get("Q_ENABLE", 0) >= 1)

    @property
    def mode_type(self) -> int:
        """MAV_TYPE whose mode numbers this vehicle uses."""
        return 1 if self.kind == "plane" else self.vehicle_type or 2

    def start_write(self, wanted: list[dict], kept: list[dict] | None = None) -> WriteJob:
        """wanted: [{"name", "value", "bits"?}]  -> starts a write job in the background."""
        self._require()
        job = WriteJob(id=uuid.uuid4().hex[:8], total=len(wanted), kept=kept or [])
        self.jobs[job.id] = job
        start_thread(self._run_write, job, wanted)
        return job

    def _run_write(self, job: WriteJob, wanted: list[dict]) -> None:
        conn, results = self.conn, {}
        try:
            self._same_link(conn)
            if not self.params or len(self.params) < self.param_count:
                job.phase = _("reading parameters")
                self.fetch_params()
            job.phase = _("making a backup")
            job.backup = str(self.backup())

            meta_ver = versions.closest_version(self.fw_version)
            order = {n: i for i, n in enumerate(ENABLERS)}
            pending = sorted(wanted, key=lambda p: (order.get(p["name"], len(order)), p["name"]))

            for round_no in range(2):
                job.phase = _("writing") if round_no == 0 else _("writing newly visible parameters")
                still_missing = []
                for p in pending:
                    name = p["name"]
                    self._same_link(conn)
                    if self.armed:
                        raise VehicleError(_("The vehicle was ARMED during writing, stopped"))
                    if name not in self.params:
                        still_missing.append(p)
                        continue
                    old = self.params[name]
                    value = float(p["value"])
                    if p.get("bits") is not None:
                        value = float((int(old) if math.isfinite(old) else 0) | int(p["bits"]))
                    try:
                        self._check_exact(name, value)
                        if same_value(old, value):
                            results[name] = {"name": name, "status": "same", "old": old, "new": value}
                        else:
                            got = self.set_param(name, value)
                            reboot = versions.describe(name, meta_ver, self.kind)["reboot"]
                            job.reboot_needed |= reboot or name == "FENCE_TYPE"          # with the fence on, ArduPilot watches a new type only then
                            results[name] = {"name": name, "status": "written", "old": old, "new": got,
                                             "reboot": reboot}
                    except VehicleError as e:
                        results[name] = {"name": name, "status": "failed", "old": old, "new": value,
                                         "error": str(e)}
                    job.done = len(results)
                pending = still_missing
                if not pending:
                    break
                # Sub-parameters of the enabled groups (e.g. INS_HNTCH_*) may have joined the list
                job.phase = _("refreshing the parameter list")
                self.fetch_params()

            for p in pending:
                results[p["name"]] = {"name": p["name"], "status": "not_on_vehicle", "new": p["value"]}
                job.reboot_needed = True
            job.results = [results[p["name"]] for p in wanted if p["name"] in results]
            job.done = len(job.results)
            job.state = "done"
            job.phase = _("finished")
        except Exception as e:  # noqa: BLE001
            job.results = list(results.values())
            changed = [n for n, r in results.items() if r["status"] == "written"]
            job.error = str(e)
            if changed:
                job.error += " — " + _("already changed on the vehicle: {names}", names=", ".join(changed))
            job.phase = _("error")
            job.state = "failed"


VEHICLE = Vehicle()
VEHICLE.recorder = RECORDER
