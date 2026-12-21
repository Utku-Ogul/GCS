"""Helpers for the feature cases: a UDP peer that talks real MAVLink, and a clock the test can move."""
from __future__ import annotations

import socket
import time

from pymavlink.dialects.v20 import ardupilotmega as mav

from app.vehicle import signing_timestamp

H = {"X-GCS-Request": "1"}
A, B, C = ("browser-a-0123456789", "browser-b-0123456789", "browser-c-0123456789")


def hdr(client: str | None = None, **extra) -> dict:
    h = {**H, "X-GCS-Seen-Mode": "LOITER", "X-GCS-Seen-Age-Ms": "100", **extra}
    if client:
        h["X-GCS-Client"] = client
    return h


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class _Out:
    def __init__(self):
        self.buf = b""

    def write(self, b):
        self.buf += bytes(b)


class Encoder:
    """Produces the bytes of single packets, signed if a key is given."""

    def __init__(self, sysid=1, comp=1, key: bytes | None = None, ts_offset: int = 0):
        self.out = _Out()
        self.mav = mav.MAVLink(self.out, srcSystem=sysid, srcComponent=comp)
        if key:
            self.sign(key, ts_offset)

    def sign(self, key: bytes | None, ts_offset: int = 0):
        s = self.mav.signing
        s.secret_key, s.sign_outgoing, s.link_id = key, key is not None, 0
        # like a real vehicle, never backwards: on Windows the clock of Python 3.11 stands still for 16 ms
        s.timestamp = max(signing_timestamp(), s.timestamp) + ts_offset

    def __getattr__(self, name):
        def make(*args, **kw) -> bytes:
            self.out.buf = b""
            getattr(self.mav, name + "_send")(*args, **kw)
            return self.out.buf
        return make

    def hb(self, armed=False) -> bytes:
        base = mav.MAV_MODE_FLAG_SAFETY_ARMED if armed else 0
        return self.heartbeat(mav.MAV_TYPE_QUADROTOR, mav.MAV_AUTOPILOT_ARDUPILOTMEGA, base, 0, 3)

    def other_hb(self, mav_type=mav.MAV_TYPE_GCS) -> bytes:
        return self.heartbeat(mav_type, mav.MAV_AUTOPILOT_INVALID, 0, 0, 3)

    def att(self, roll=0.0) -> bytes:
        return self.attitude(1, roll, 0, 0, 0, 0, 0)


class Peer(Encoder):
    """An Encoder with its own UDP port that sends to the GCS and reads what comes back."""

    def __init__(self, port: int, sysid=1, comp=1, key=None):
        super().__init__(sysid, comp, key)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.setblocking(False)
        self.to = ("127.0.0.1", port)
        self.rx = mav.MAVLink(None)
        self.rx.robust_parsing = True
        self.addr = "127.0.0.1:%d" % self.sock.getsockname()[1]

    def tx(self, *packets: bytes):
        for p in packets:
            self.sock.sendto(p, self.to)

    def received(self) -> list:
        msgs = []
        while True:
            try:
                data = self.sock.recv(65535)
            except BlockingIOError:
                return msgs
            msgs += self.rx.parse_buffer(data) or []

    def close(self):
        self.sock.close()


def drain(conn, settle=0.02) -> list:
    """All messages the link accepts right now."""
    time.sleep(settle)
    out = []
    while (m := conn.recv_msg()) is not None:
        out.append(m)
    return out


def wait(pred, timeout=3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())
