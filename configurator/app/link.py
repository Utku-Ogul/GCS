"""Opening the MAVLink link, with protection of the UDP side.

pymavlink's UDP server accepts every sender and sends all our packets (commands too) to every address it has ever seen.
GuardedUdp instead locks onto the first address that sends a valid ArduPilot heartbeat, ignores everybody else and limits
the message rate. An address can be forged on a local network: only MAVLink2 signing proves who the sender is.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import time

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402

from . import platform_files  # noqa: E402
from .i18n import _  # noqa: E402
from .settings import SETTINGS  # noqa: E402

M = mavutil.mavlink
SOURCE_SYSTEM = 254          # QGC uses 255; avoid a clash
SOURCE_COMPONENT = 190       # MAV_COMP_ID_MISSIONPLANNER
LOCK_TIMEOUT_S = 5.0         # a silent sender loses the lock after this time (vehicle rebooted, new port)
BUDGET_PER_S = 2000          # far above a normal link (a few hundred messages per second)
TCP_TIMEOUT_S = 5.0          # an address that does not answer; the system itself would wait for minutes
MAX_DATAGRAMS = 500          # handled per read, so a flood cannot keep the reader in one call

# Never dropped by the flood guard: state, warnings, answers and transfers
KEEP = frozenset(getattr(M, "MAVLINK_MSG_ID_" + n) for n in (
    "HEARTBEAT", "SYS_STATUS", "STATUSTEXT", "COMMAND_ACK", "PARAM_VALUE", "RADIO_STATUS", "AUTOPILOT_VERSION", "HOME_POSITION",
    "MISSION_ITEM", "MISSION_REQUEST", "MISSION_CURRENT", "MISSION_REQUEST_LIST", "MISSION_COUNT", "MISSION_CLEAR_ALL",
    "MISSION_ITEM_REACHED", "MISSION_ACK", "MISSION_REQUEST_INT", "MISSION_ITEM_INT", "LOG_ENTRY", "LOG_DATA",
    "FILE_TRANSFER_PROTOCOL", "MAG_CAL_PROGRESS", "MAG_CAL_REPORT", "FENCE_STATUS"))


# MAVLink components that are never the vehicle, whatever autopilot type they claim (the same list as pymavlink)
NOT_A_VEHICLE = frozenset({M.MAV_TYPE_GCS, M.MAV_TYPE_GIMBAL, M.MAV_TYPE_ADSB, M.MAV_TYPE_ONBOARD_CONTROLLER})


def from_autopilot(heartbeat) -> bool:
    return heartbeat.autopilot == M.MAV_AUTOPILOT_ARDUPILOTMEGA and heartbeat.type not in NOT_A_VEHICLE


class LinkRefused(Exception):
    """The address is not allowed by the security settings, or it is not an address we know."""


class FloodGuard:
    """Message budget per second, on whole packets and before they are parsed."""

    def __init__(self) -> None:
        self.dropped = 0
        self._start = None
        self._count = 0
        self._last_drop = None

    def filter(self, data: bytes, now: float) -> bytes:
        if not SETTINGS.get("flood_guard"):
            return data
        if self._start is None or now - self._start >= 1.0:
            self._start, self._count = now, 0
        out, i, n = [], 0, len(data)
        while i < n:
            if data[i] == 0xFD and i + 12 <= n:
                size = data[i + 1] + 12 + (13 if data[i + 2] & 1 else 0)
                msg_id = data[i + 7] | data[i + 8] << 8 | data[i + 9] << 16
            elif data[i] == 0xFE and i + 8 <= n:
                size, msg_id = data[i + 1] + 8, data[i + 5]
            else:                                  # not a packet boundary: the rest counts as one message
                size, msg_id = n - i, None
            self._count += 1
            if self._count > BUDGET_PER_S and msg_id not in KEEP:
                self.dropped += 1
                self._last_drop = now
            else:
                out.append(data[i:i + size])
            i += size
        return b"".join(out)

    def active(self, now: float) -> bool:
        return self._last_drop is not None and now - self._last_drop < 3.0


class GuardedUdp(mavutil.mavudp):
    def __init__(self, host: str, port: int, server: bool = True, clock=time.monotonic) -> None:
        self.clock = clock
        self.flood = FloodGuard()
        self.locked: tuple | None = None
        self._last_rx = 0.0
        self.foreign_dropped = 0
        # Same fields as mavutil.mavudp.__init__, but with our own socket options: on Windows pymavlink would let other programs
        # share the listening port, and would occupy the port number of the other side when sending.
        self.port = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_server, self.broadcast, self.last_address, self.timeout = server, False, None, 10
        self.clients, self.clients_last_alive, self.resolved_destination_addr = set(), {}, None
        try:
            if server:
                platform_files.listen_option(self.port)
                self.port.bind((host, port))
            else:
                self.destination_addr = (host, port)
                if platform_files.WINDOWS:          # there a socket can only receive after bind
                    self.port.bind(("127.0.0.1" if _loopback(host) else "0.0.0.0", 0))      # nosec B104 - outgoing link, free port
            self.port.setblocking(False)
        except OSError:
            self.port.close()
            raise
        mavutil.mavfile.__init__(self, self.port.fileno(), f"{host}:{port}", source_system=SOURCE_SYSTEM,
                                 source_component=SOURCE_COMPONENT, input=server)

    @property
    def port_number(self) -> int:
        return self.port.getsockname()[1]

    # ------------------------------------------------------------------ lock
    def _expire(self, now: float) -> None:
        if self.locked and now - self._last_rx > LOCK_TIMEOUT_S:
            self.locked = None

    def release_lock(self) -> None:
        self.locked = None

    def _has_autopilot_heartbeat(self, data: bytes) -> bool:
        """Checked with a separate parser, so refused bytes never reach the real one. With a signing key active the
        heartbeat must be signed: otherwise anybody could hold the lock without being the vehicle."""
        p = M.MAVLink(None)
        p.robust_parsing = True
        p.signing.secret_key = self.mav.signing.secret_key
        p.signing.timestamp = self.mav.signing.timestamp
        try:
            msgs = p.parse_buffer(data) or []
        except Exception:      # noqa: BLE001 — anything unparsable is simply not a heartbeat
            return False
        return any(m.get_type() == "HEARTBEAT" and from_autopilot(m) for m in msgs)

    def _accept(self, data: bytes, addr: tuple, now: float) -> bool:
        if not SETTINGS.get("source_lock"):
            if self.udp_server:
                self.clients.add(addr)
                self.clients_last_alive[addr] = time.time()
            return True
        if not self.udp_server:
            if addr == (self.resolved_destination_addr or self.destination_addr[0], self.destination_addr[1]) \
                    or addr == self.destination_addr:
                return True
            self.foreign_dropped += 1
            return False
        self._expire(now)
        if self.locked is None:
            if not self._has_autopilot_heartbeat(data):
                return False
            self.locked = addr
        elif addr != self.locked:
            self.foreign_dropped += 1
            return False
        self._last_rx = now
        return True

    # ------------------------------------------------------------------ socket
    def recv(self, n=None):
        for _i in range(MAX_DATAGRAMS):
            try:
                data, addr = self.port.recvfrom(mavutil.UDP_MAX_PACKET_LEN)
            except OSError as e:
                if e.errno in platform_files.UDP_RESET:
                    continue
                if e.errno in platform_files.UDP_EMPTY:
                    return ""
                raise
            now = self.clock()
            if data and self._accept(data, addr, now):
                data = self.flood.filter(data, now)
                if data:
                    return data
        return ""

    def write(self, buf) -> None:
        if not self.udp_server or not SETTINGS.get("source_lock"):
            super().write(buf)
        elif self.locked:
            try:
                self.port.sendto(buf, self.locked)
            except OSError:
                pass

    def stats(self) -> dict:
        now = self.clock()
        self._expire(now)
        return {"locked": f"{self.locked[0]}:{self.locked[1]}" if self.locked else None, "foreign_dropped": self.foreign_dropped,
                "flood_dropped": self.flood.dropped, "flooding": self.flood.active(now)}


class TimedTcp(mavutil.mavtcp):
    """pymavlink tries an address that does not answer 6 times for about two minutes each. Here a try ends after TCP_TIMEOUT_S, only the
    reader reconnects (not the thread that sends as well, which would open a second connection), and never after close()."""
    _closed = False

    def do_connect(self) -> None:
        if self._closed:
            raise OSError("closed")
        port = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            port.settimeout(TCP_TIMEOUT_S)
            port.connect(self.destination_addr)
            port.setblocking(False)
            port.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            port.close()
            raise
        self.port, self.fd = port, port.fileno()
        if self._closed:                       # closed while it was connecting
            self._drop()
            raise OSError("closed")

    def _drop(self) -> None:
        port, self.port, self.fd = self.port, None, None
        if port is not None:
            port.close()

    def close(self) -> None:
        self._closed = True
        self._drop()

    def recv(self, n=None):
        if self.port is None:
            self.do_connect()                  # fails: the reader waits a little and tries again
        try:
            data = self.port.recv(self.mav.bytes_needed() if n is None else n)
        except (BlockingIOError, InterruptedError):
            return b""
        except OSError:
            data = b""
        if not data:                           # the other side closed the connection
            self._drop()
        return data

    def write(self, buf) -> None:
        port = self.port
        if port is not None:
            try:
                port.send(buf)
            except OSError:                    # the reader notices it as well
                pass


# ----------------------------------------------------------------- address
_NET = re.compile(r"(?:(udpin|udp|udpout|udpbcast|tcpin|tcp|mcast):)?([\w.\-]*):(\d{1,5})", re.ASCII)
WILDCARDS = ("", "0.0.0.0")      # nosec B104 — compared with, not bound


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def open_link(url: str, baud: int):
    """mavutil.mavlink_connection with our rules for everything that listens on the network."""
    m = _NET.fullmatch(url)
    kind, host, port = m.groups() if m else (None, "", None)
    # Everything else is a serial port. pymavlink knows more forms, and must not see them: other servers on the network, log files,
    # and it even starts a file whose name looks like a program.
    if (m and int(port) > 65535) or (not m and ((":" in url and not url.startswith("/dev/")) or os.path.isfile(url))):
        raise LinkRefused(_("{url} is not a valid address. Examples: udpin:127.0.0.1:14551, tcp:127.0.0.1:5760, /dev/ttyACM0, COM3", url=url))
    if m and kind in (None, "udp"):
        kind = "udpin"                        # pymavlink: plain host:port listens
    if kind in ("udpin", "tcpin", "mcast", "udpbcast") and SETTINGS.get("local_only"):
        if kind in ("udpin", "tcpin") and host in WILDCARDS:
            host = "127.0.0.1"
        if kind in ("mcast", "udpbcast") or not _loopback(host):
            raise LinkRefused(_("Listening on the network is off: turn off \"Only this computer\" in Settings > Security to use {url}", url=url))
        url = f"{kind}:{host}:{port}"
    if kind in ("udpin", "udpout"):
        return GuardedUdp(host, int(port), server=kind == "udpin")
    if kind == "tcp":
        return TimedTcp(f"{host}:{port}", autoreconnect=True, source_system=SOURCE_SYSTEM, source_component=SOURCE_COMPONENT)
    return mavutil.mavlink_connection(url, baud=baud, source_system=SOURCE_SYSTEM, source_component=SOURCE_COMPONENT,
                                      autoreconnect=True)
