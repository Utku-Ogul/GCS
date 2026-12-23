"""The serial cable is pulled out in flight and plugged in again. Linux only: a pair of pseudo terminals stands in for the USB device."""
import os
import time

import pytest

pty = pytest.importorskip("pty", reason="pseudo terminals exist only on Linux and macOS")
tty = pytest.importorskip("tty")

from app import link  # noqa: E402


class Usb:
    """The device file changes with every plug, the link in by-id stays the same."""
    def __init__(self, folder):
        self.link = folder / "usb-radio-if00"

    def plug(self):
        self.master, slave = pty.openpty()
        tty.setraw(slave)                     # no echo
        os.set_blocking(self.master, False)
        self.device = os.ttyname(slave)
        self.link.symlink_to(self.device)
        self.slave = slave

    def pull(self):
        os.close(self.master)
        os.close(self.slave)
        self.link.unlink()


@pytest.fixture
def usb(tmp_path, monkeypatch):
    folder = tmp_path / "by-id"
    folder.mkdir()
    monkeypatch.setattr(link, "BY_ID", folder)
    u = Usb(folder)
    u.plug()
    return u


def read(conn, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if data := conn.recv(100):
                return data
        except OSError:
            pass
        time.sleep(0.02)
    return b""


def test_comes_back_under_another_name(usb):
    first = usb.device
    conn = link.open_link(first, 57600)
    os.write(usb.master, b"one")
    assert read(conn) == b"one"
    usb.pull()
    with pytest.raises(OSError):
        for _i in range(3):
            conn.recv(10)
    hold = pty.openpty()                      # another program takes the old number
    conn.write(b"lost")                       # no exception, no waiting
    usb.plug()
    assert usb.device != first
    os.write(usb.master, b"two")
    time.sleep(0.05)
    assert read(conn) in (b"two", b"")         # bytes from before the opening may be dropped by the system
    os.write(usb.master, b"three")
    assert read(conn) == b"three"
    conn.write(b"command")
    time.sleep(0.05)
    assert os.read(usb.master, 100) == b"command"
    conn.close()
    with pytest.raises(OSError):
        conn.recv(10)
    os.close(hold[0])
    os.close(hold[1])


def test_device_without_a_lasting_name(usb):
    usb.link.unlink()
    assert link.lasting_name(usb.device) == usb.device
    assert link.lasting_name("/dev/does-not-exist") == "/dev/does-not-exist"


def test_device_that_takes_no_more_bytes(usb, monkeypatch):
    monkeypatch.setattr(link, "WRITE_TIMEOUT_S", 0.1)
    conn = link.open_link(usb.device, 57600)
    start = time.monotonic()
    for _i in range(5):
        conn.write(b"x" * 20_000)
    assert time.monotonic() - start < 3
    conn.close()
