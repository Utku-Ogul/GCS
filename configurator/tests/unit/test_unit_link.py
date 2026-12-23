"""Address rules of open_link and the source lock of GuardedUdp. The socket is an object in memory: nothing is opened."""
import errno
import socket
import time
from types import SimpleNamespace

import pytest

from app.link import SOURCE_COMPONENT
from app import link
from app.settings import SETTINGS
from app.vehicle import signing_timestamp
from test_unit_vehicle_rig import M, Out, hb, text

KEY = bytes(range(32))
A, B, C = ("127.0.0.1", 1001), ("127.0.0.1", 1002), ("10.0.0.9", 1001)
GCS = dict(mav_type=M.MAV_TYPE_GCS, autopilot=M.MAV_AUTOPILOT_INVALID)


class FakeSocket:
    def __init__(self, *_a):
        self.rx, self.tx, self.bound, self.closed, self.send_error = [], [], None, False, None
        FakeSocket.made.append(self)

    def setsockopt(self, *_a): pass
    def setblocking(self, _on): pass
    def fileno(self): return -1
    def connect(self, addr): pass
    def close(self): self.closed = True
    def getsockname(self): return self.bound

    def bind(self, addr):
        if not 0 <= addr[1] <= 65535:
            raise OverflowError("bind(): port must be 0-65535.")
        self.bound = addr

    def recvfrom(self, _n):
        if not self.rx:
            raise BlockingIOError(errno.EAGAIN, "nothing there")
        x = self.rx.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    def sendto(self, buf, addr):
        if self.send_error:
            raise self.send_error
        self.tx.append((bytes(buf), addr))


@pytest.fixture(autouse=True)
def sockets(monkeypatch):
    """No test of this file can open a real socket or port."""
    FakeSocket.made = []
    names = {k: getattr(socket, k) for k in ("AF_INET", "SOCK_DGRAM", "SOL_SOCKET", "SO_REUSEADDR", "SO_BROADCAST", "error")}
    fake = SimpleNamespace(socket=FakeSocket, gethostbyname=lambda h: {"drone.local": "10.0.0.5"}.get(h, h), **names)
    monkeypatch.setattr(link, "socket", fake)
    monkeypatch.setattr(link.mavutil, "socket", fake)
    return FakeSocket.made


@pytest.fixture
def other(monkeypatch):
    """Records what is passed on to pymavlink's own link types."""
    calls = []
    monkeypatch.setattr(link.mavutil, "mavlink_connection", lambda url, **kw: calls.append((url, kw)) or "other link")
    return calls


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def udp():
    c = link.GuardedUdp("127.0.0.1", 14550, clock=Clock())
    return c


def raw(msg):
    return bytes(msg.get_msgbuf())


def signed(key=KEY, offset=0, sysid=1):
    out = Out()
    m = M.MAVLink(out, srcSystem=sysid, srcComponent=1)
    s = m.signing
    s.secret_key, s.sign_outgoing, s.timestamp = key, True, signing_timestamp() + offset
    m.heartbeat_send(2, 3, 0, 0, 3)
    return out.packets[0]


def rx(c, *datagrams):
    c.port.rx += list(datagrams)
    out = []
    while m := c.recv_msg():
        out.append(m)
    return out


# ------------------------------------------------------------------ open_link: which class, which address
@pytest.mark.parametrize("url,bound", [
    ("udpin:127.0.0.1:14551", ("127.0.0.1", 14551)), ("udp:127.0.0.1:14551", ("127.0.0.1", 14551)),
    ("127.0.0.1:14551", ("127.0.0.1", 14551)), ("udpin:localhost:14551", ("localhost", 14551)),
    ("localhost:14551", ("localhost", 14551)), ("udpin:127.0.0.2:1", ("127.0.0.2", 1)), ("udpin:127.0.0.1:65535", ("127.0.0.1", 65535)),
    ("udpin:0.0.0.0:14551", ("127.0.0.1", 14551)), ("udpin::14551", ("127.0.0.1", 14551)), ("udp:0.0.0.0:14551", ("127.0.0.1", 14551)),
    ("0.0.0.0:14551", ("127.0.0.1", 14551))])
def test_listening_only_on_this_computer(sockets, other, url, bound):
    c = link.open_link(url, 57600)
    assert isinstance(c, link.GuardedUdp) and c.udp_server is True
    assert [s.bound for s in sockets] == [bound] and other == []
    assert (c.mav.srcSystem, c.mav.srcComponent) == (254, SOURCE_COMPONENT)


@pytest.mark.parametrize("url", [
    "udpin:192.168.1.5:14550", "udp:10.0.0.1:14550", "192.168.1.5:14550", "udpin:example.com:14550", "udpin:localhost.evil.com:14550",
    "udpin:128.0.0.1:14550", "udpin:0:14550", "udpin:127.1:14550", "tcpin:192.168.1.5:5760", "mcast::14550", "mcast:239.255.145.50:14550",
    "udpbcast:192.168.1.255:14550", "udpbcast:127.0.0.1:14550"])
def test_listening_on_the_network_is_refused(sockets, other, url):
    with pytest.raises(link.LinkRefused, match="Only this computer"):
        link.open_link(url, 57600)
    assert sockets == [] and other == []


@pytest.mark.parametrize("url,bound", [("udpin:0.0.0.0:14550", ("0.0.0.0", 14550)), ("udpin:192.168.1.5:14550", ("192.168.1.5", 14550)),
                                       ("udpin::14550", ("", 14550)), ("192.168.1.5:14550", ("192.168.1.5", 14550))])
def test_listening_on_the_network_when_allowed(sockets, other, url, bound):
    """Also with "Only this computer" off the guarded class is used, never pymavlink's open UDP server."""
    SETTINGS.force(local_only=False)
    assert isinstance(link.open_link(url, 57600), link.GuardedUdp)
    assert [s.bound for s in sockets] == [bound] and other == []


@pytest.mark.parametrize("local", [True, False])
def test_udpout(sockets, other, local):
    SETTINGS.force(local_only=local)
    c = link.open_link("udpout:192.168.1.5:14550", 57600)
    assert isinstance(c, link.GuardedUdp) and c.udp_server is False and other == []
    assert sockets[0].bound in (None, ("0.0.0.0", 0)), "a free port (Windows) or none, never the port number of the other side"
    c.mav.heartbeat_send(6, 8, 0, 0, 0)
    assert [a for _b, a in sockets[0].tx] == [("192.168.1.5", 14550)]


@pytest.mark.parametrize("url,baud", [("/dev/ttyACM0", 115200), ("/dev/serial/by-id/usb-Hex_Cube-if00", 57600), ("COM3", 921600)])
def test_serial_ports_are_opened_as_they_are(sockets, other, monkeypatch, url, baud):
    monkeypatch.setattr(link, "SteadySerial", lambda *a, **kw: (a, kw))
    assert link.open_link(url, baud) == ((url, baud), {"source_system": 254, "source_component": SOURCE_COMPONENT})
    assert other == [] and sockets == []


# ------------------------------------------------------------------ TCP client
@pytest.fixture
def real_sockets(sockets, monkeypatch):
    """Only for the TCP client: both ends are on this computer."""
    monkeypatch.setattr(link, "socket", socket)


@pytest.fixture
def tcp_server(real_sockets):
    s = socket.create_server(("127.0.0.1", 0))
    s.settimeout(5)
    yield s
    s.close()


def _until(pred, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_tcp_reads_writes_and_connects_again(tcp_server):
    c = link.open_link(f"tcp:127.0.0.1:{tcp_server.getsockname()[1]}", 57600)
    a, _addr = tcp_server.accept()
    a.sendall(b"abc")
    got = []
    assert _until(lambda: got.append(c.recv(16)) or b"abc" in got) and c.recv(16) == b""
    c.write(b"xyz")
    a.settimeout(3)
    assert a.recv(16) == b"xyz"
    a.close()
    assert _until(lambda: c.recv(16) == b"" and c.port is None)
    c.write(b"lost")                          # the sending thread never opens a second connection
    assert c.port is None
    c.recv(16)
    b, _addr = tcp_server.accept()
    c.write(b"back")
    b.settimeout(3)
    assert b.recv(16) == b"back" and c.fd == c.port.fileno()
    b.close(); c.close()


def test_tcp_stays_closed(tcp_server):
    c = link.open_link(f"tcp:127.0.0.1:{tcp_server.getsockname()[1]}", 57600)
    c.close(); c.close()
    with pytest.raises(OSError):
        c.recv(16)
    assert c.port is None


def test_tcp_refused_at_once(real_sockets):
    s = socket.create_server(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    t = time.monotonic()
    with pytest.raises(OSError):
        link.open_link(f"tcp:127.0.0.1:{port}", 57600)
    assert time.monotonic() - t < 4


def test_tcp_address_that_does_not_answer(real_sockets, monkeypatch):
    """pymavlink alone would wait for minutes here, and the operator could not even close the program."""
    waits = []

    class Silent:
        def settimeout(self, s): waits.append(s)
        def connect(self, _a): raise TimeoutError("timed out")
        def close(self): waits.append("closed")
    monkeypatch.setattr(link, "socket", SimpleNamespace(socket=lambda *_a: Silent(), AF_INET=2, SOCK_STREAM=1))
    with pytest.raises(OSError):
        link.open_link("tcp:192.0.2.1:5760", 57600)
    assert waits == [link.TCP_TIMEOUT_S, "closed"]


@pytest.mark.parametrize("url,passed", [("tcpin:0.0.0.0:5760", "tcpin:127.0.0.1:5760"), ("tcpin::5760", "tcpin:127.0.0.1:5760"),
                                        ("tcpin:127.0.0.1:5760", "tcpin:127.0.0.1:5760")])
def test_tcp_server_is_moved_to_this_computer(other, url, passed):
    link.open_link(url, 57600)
    assert [u for u, _kw in other] == [passed]


@pytest.mark.parametrize("url", ["tcpin:0.0.0.0:5760", "mcast:239.255.145.50:14550", "udpbcast:192.168.1.255:14550"])
def test_other_listeners_when_allowed(other, url):
    SETTINGS.force(local_only=False)
    link.open_link(url, 57600)
    assert [u for u, _kw in other] == [url]


@pytest.mark.parametrize("url", ["udpin:127.0.0.1", "udpin:127.0.0.1:port", "udpin:127.0.0.1:99999999", "udpin:127.0.0.1:65536", "udpin:[::1]:14550", "udpin:"])
def test_malformed_udp_address_opens_nothing(sockets, url):
    with pytest.raises(link.LinkRefused, match="not a valid address"):
        link.open_link(url, 57600)
    assert sockets == []


@pytest.mark.parametrize("url", [":14550", "udpin:0.0.0.0:014550", "udpin:0.0.0.0: 14550", "udpin:0.0.0.0:+14550", "0.0.0.0:014550"])
def test_unusual_spelling_does_not_open_the_network(sockets, url):
    if url != ":14550":
        with pytest.raises(link.LinkRefused):
            link.open_link(url, 57600)
        assert sockets == []
        return
    c = link.open_link(url, 57600)
    assert isinstance(c, link.GuardedUdp) and sockets[0].bound[0] == "127.0.0.1"


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("url", ["wsserver:0.0.0.0:5760", "ws://10.0.0.1:80", "uds:/tmp/x", "unix:/tmp/x", "csv:/tmp/x.csv", "tcp:127.0.0.1", "UDPIN:0.0.0.0:14550"])
def test_other_link_types_of_pymavlink_are_refused(sockets, other, url, local):
    SETTINGS.force(local_only=local)
    with pytest.raises(link.LinkRefused):
        link.open_link(url, 57600)
    assert other == [] and sockets == []


@pytest.mark.parametrize("path", ["home/x/bin/tool", "firmware.elf", "old.tlog", "flight.bin"])
def test_a_file_is_not_an_address(other, monkeypatch, tmp_path, path):
    f = tmp_path / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("", encoding="utf-8")
    with pytest.raises(link.LinkRefused):
        link.open_link(str(f), 57600)
    monkeypatch.chdir(f.parent)                             # Windows: the full path has a colon, the short one has not
    with pytest.raises(link.LinkRefused):
        link.open_link(f.name, 57600)
    assert other == []


@pytest.mark.parametrize("host,want", [("localhost", True), ("127.0.0.1", True), ("127.255.255.254", True), ("0.0.0.0", False), ("", False),
                                       ("10.0.0.1", False), ("127.0.0.1.evil", False), ("::1", True), ("999.0.0.1", False)])
def test_loopback(host, want):
    assert link._loopback(host) is want


# ------------------------------------------------------------------ source lock: receiving
def test_only_an_ardupilot_heartbeat_takes_the_lock(udp):
    assert rx(udp, (raw(text("hello")), A), (raw(hb(sysid=255, **GCS)), A), (b"\xfd\x00garbage", A), (b"", A)) == []
    assert udp.locked is None and udp.stats()["locked"] is None
    assert [m.get_type() for m in rx(udp, (raw(hb()), A))] == ["HEARTBEAT"]
    assert udp.locked == A and udp.stats()["locked"] == "127.0.0.1:1001"


@pytest.mark.parametrize("mav_type", [M.MAV_TYPE_GCS, M.MAV_TYPE_GIMBAL, M.MAV_TYPE_ADSB, M.MAV_TYPE_ONBOARD_CONTROLLER])
def test_component_claiming_ardupilot_does_not_take_the_lock(udp, mav_type):
    assert rx(udp, (raw(hb(mav_type=mav_type)), A)) == [] and udp.locked is None


def test_heartbeat_inside_a_larger_datagram(udp):
    got = rx(udp, (raw(text("x")) + raw(hb()) + raw(text("y")), A))
    assert [m.get_type() for m in got] == ["STATUSTEXT", "HEARTBEAT", "STATUSTEXT"] and udp.locked == A


@pytest.mark.parametrize("damage", [lambda p: p[:-1], lambda p: p[1:], lambda p: p[:12] + bytes([p[12] ^ 1]) + p[13:]])
def test_damaged_heartbeat_does_not_take_the_lock(udp, damage):
    assert rx(udp, (damage(raw(hb())), A)) == [] and udp.locked is None


@pytest.mark.parametrize("intruder", [B, C])
def test_port_and_host_both_belong_to_the_lock(udp, intruder):
    rx(udp, (raw(hb()), A))
    assert rx(udp, (raw(hb(True)), intruder), (raw(text("ok")), A))[0].get_type() == "STATUSTEXT"
    assert udp.locked == A and udp.foreign_dropped == 1


@pytest.mark.parametrize("silence,takes", [(4.9, False), (5.0, False), (5.1, True)])
def test_lock_expires_after_five_seconds(udp, silence, takes):
    rx(udp, (raw(hb()), A))
    udp.clock.t += silence
    assert bool(rx(udp, (raw(hb()), B))) is takes
    assert udp.locked == (B if takes else A)


@pytest.mark.parametrize("back", [A, C], ids=["same address", "new port after a reboot"])
@pytest.mark.parametrize("silence", [5.1, 60, 3600])
def test_another_vehicle_on_the_port_never_takes_over(udp, silence, back):
    """Found with two vehicles on one port: ours was silent for 7 s, the lock went to the other one and stayed there. RTL then went to
    the wrong address, and ours was refused when it was back."""
    rx(udp, (raw(hb(sysid=1)), A))
    udp.clock.t += silence
    assert rx(udp, (raw(hb(sysid=2)), B), (raw(hb(sysid=2)), B)) == []
    udp.write(b"RTL")
    assert [to for _b, to in udp.port.tx] == [A]                              # the way there may still work
    assert len(rx(udp, (raw(hb(sysid=2)), B), (raw(hb(sysid=1)), back))) == 1 and udp.locked == back
    udp.write(b"RTL")
    assert [to for _b, to in udp.port.tx] == [A, back]


def test_two_vehicles_behind_one_address_do_not_lose_ours(udp):
    rx(udp, (raw(hb(sysid=1)), A))
    udp.clock.t += 6
    assert rx(udp, (raw(hb(sysid=2)) + raw(hb(sysid=1)), B)) and udp.locked == B


def test_the_vehicle_stays_the_same_when_the_lock_is_released(udp):
    """An unsigned sender loses the lock; the key belongs to this system ID."""
    rx(udp, (raw(hb(sysid=1)), A))
    udp.release_lock()
    assert rx(udp, (raw(hb(sysid=2)), B)) == [] and rx(udp, (raw(hb(sysid=1)), C)) and udp.locked == C


def test_every_packet_of_the_owner_keeps_the_lock(udp):
    rx(udp, (raw(hb()), A))
    for _i in range(5):
        udp.clock.t += 4
        rx(udp, (raw(text("x")), A))
    assert rx(udp, (raw(hb()), B)) == [] and udp.locked == A


def test_refused_packets_do_not_keep_the_lock(udp):
    rx(udp, (raw(hb()), A))
    for _i in range(3):
        udp.clock.t += 2
        rx(udp, (raw(text("x")), B))
    assert udp.stats()["locked"] is None


def test_release_lock(udp):
    rx(udp, (raw(hb()), A))
    udp.release_lock()
    assert udp.locked is None and rx(udp, (raw(hb()), B)) and udp.locked == B


@pytest.mark.parametrize("packet,takes", [(lambda: raw(hb()), False), (lambda: signed(bytes(32 * [7])), False), (lambda: signed(), True),
                                          (lambda: signed(offset=-7_000_000), False)])      # recorded 70 s ago
def test_with_a_key_only_the_vehicle_takes_the_lock(udp, packet, takes):
    udp.setup_signing(KEY, sign_outgoing=True, allow_unsigned_callback=lambda *_a: False, initial_timestamp=signing_timestamp())
    assert bool(rx(udp, (packet(), A))) is takes and udp.locked == (A if takes else None)


def test_checking_a_stranger_leaves_the_parser_alone(udp):
    before = (udp.mav.total_bytes_received, udp.mav.total_receive_errors, udp.mav.buf_len())
    rx(udp, (b"\xfd\xff\x00", A), (raw(text("x")), B))
    assert (udp.mav.total_bytes_received, udp.mav.total_receive_errors, udp.mav.buf_len()) == before


@pytest.mark.parametrize("data", [b"", b"\xfd", b"\xfe\x09", bytes(300), b"\xfd" * 300, raw(hb())[:20]])
def test_unparsable_bytes_are_not_a_heartbeat(udp, data):
    assert udp._autopilots(data) == []


def test_parser_error_is_not_a_heartbeat(udp, monkeypatch):
    packet = raw(hb())
    monkeypatch.setattr(link.M.MAVLink, "parse_buffer", lambda *_a: 1 / 0)
    assert udp._autopilots(packet) == []


# ------------------------------------------------------------------ socket errors
@pytest.mark.parametrize("code", [errno.EAGAIN, errno.EWOULDBLOCK, errno.ECONNREFUSED])
def test_nothing_to_read(udp, code):
    """ECONNREFUSED: the simulator is not started yet; the link must survive."""
    udp.port.rx.append(OSError(code, "x"))
    assert udp.recv() == ""


@pytest.mark.parametrize("code", [errno.ECONNRESET, errno.ENETRESET, 10054, 10052])
def test_reset_by_an_earlier_packet_does_not_end_the_link(udp, code):
    """Windows reports "port unreachable" for something we sent at the next read; the packets behind it still count."""
    assert [m.get_type() for m in rx(udp, OSError(code, "x"), (raw(hb()), A))] == ["HEARTBEAT"]


def test_busy_port_is_reported_and_the_socket_closed(sockets, monkeypatch):
    monkeypatch.setattr(FakeSocket, "bind", lambda self, addr: (_ for _ in ()).throw(OSError(errno.EADDRINUSE, "in use")))
    with pytest.raises(OSError, match="in use"):
        link.open_link("udpin:127.0.0.1:14550", 57600)
    assert sockets[0].closed


def test_real_socket_error_is_reported(udp):
    udp.port.rx.append(OSError(errno.EBADF, "closed"))
    with pytest.raises(OSError, match="closed"):
        udp.recv()


def test_flood_of_strangers_cannot_hold_the_reader(udp):
    rx(udp, (raw(hb()), A))
    udp.port.rx = [(b"x", B)] * 1200
    assert udp.recv() == "" and len(udp.port.rx) == 700, "at most 500 datagrams per call"


# ------------------------------------------------------------------ sending
def test_commands_go_only_to_the_locked_address(udp):
    udp.write(b"before")
    assert udp.port.tx == [], "nothing is sent to anybody before the vehicle is known"
    rx(udp, (raw(hb()), A), (raw(hb()), B))
    udp.write(b"command")
    assert udp.port.tx == [(b"command", A)]
    udp.release_lock()
    udp.write(b"after")
    assert udp.port.tx == [(b"command", A)]


def test_send_error_does_not_reach_the_caller(udp):
    rx(udp, (raw(hb()), A))
    udp.port.send_error = OSError("network is down")
    udp.write(b"x")
    udp.port.send_error = None
    udp.write(b"y")
    assert udp.port.tx == [(b"y", A)]


def test_without_source_lock_everybody_is_answered(udp):
    SETTINGS.force(source_lock=False)
    assert len(rx(udp, (raw(hb()), A), (raw(hb()), B))) == 2
    udp.write(b"x")
    assert sorted(a for _b, a in udp.port.tx) == [A, B] and udp.foreign_dropped == 0


def test_client_mode_accepts_only_its_server():
    c = link.GuardedUdp("10.0.0.5", 14550, server=False, clock=Clock())
    good = ("10.0.0.5", 14550)
    got = rx(c, (raw(hb()), good), (raw(hb()), ("10.0.0.5", 14551)), (raw(hb()), ("10.0.0.6", 14550)))
    assert len(got) == 1 and c.foreign_dropped == 2
    c.write(b"x")
    assert c.port.tx == [(b"x", good)]


def test_client_mode_with_a_host_name():
    c = link.GuardedUdp("drone.local", 14550, server=False, clock=Clock())
    c.write(b"hello")                                       # resolves the name
    assert c.port.tx == [(b"hello", ("10.0.0.5", 14550))]
    assert len(rx(c, (raw(hb()), ("10.0.0.5", 14550)), (raw(hb()), ("10.0.0.6", 14550)))) == 1


def test_client_mode_without_source_lock():
    SETTINGS.force(source_lock=False)
    c = link.GuardedUdp("10.0.0.5", 14550, server=False, clock=Clock())
    assert len(rx(c, (raw(hb()), B))) == 1 and c.clients == set()


def test_stats(udp):
    assert udp.stats() == {"locked": None, "foreign_dropped": 0, "flood_dropped": 0, "flooding": False, "listening": True}
    assert udp.port_number == 14550
    rx(udp, (raw(hb()), A))
    udp.clock.t += 5.1
    assert udp.stats()["locked"] is None, "a silent sender is not shown as the vehicle"


def test_wall_clock_is_not_used_for_the_lock(udp, monkeypatch):
    rx(udp, (raw(hb()), A))
    monkeypatch.setattr(time, "time", lambda: 0.0)
    assert udp.stats()["locked"] == "127.0.0.1:1001"
    assert link.GuardedUdp("127.0.0.1", 1).clock is time.monotonic


# ------------------------------------------------------------------ packet loss of the link (pymavlink's counters over our class)
def seq_packets(seqs, sysid=1, comp=1):
    out = Out()
    m = M.MAVLink(out, srcSystem=sysid, srcComponent=comp)
    for s in seqs:
        m.seq = s
        m.heartbeat_send(2, 3, 0, 0, 3)
    return [(p, A) for p in out.packets]


@pytest.mark.parametrize("seqs,lost", [
    ([0, 1, 2, 3], 0), ([253, 254, 255, 0, 1], 0), ([254, 0], 1), ([255, 1], 1), ([10, 14], 3), ([0, 255], 254), ([7], 0),
    (list(range(250, 256)) + list(range(0, 6)), 0), ([1, 2, 4, 5, 8], 3)])
def test_lost_packets_across_the_wrap(udp, seqs, lost):
    assert len(rx(udp, *seq_packets(seqs))) == len(seqs)
    assert udp.mav_loss == lost and udp.mav_count == len(seqs)
    assert udp.packet_loss() == pytest.approx(100 * lost / (lost + len(seqs)))


def test_loss_is_counted_per_component(udp):
    """Autopilot and gimbal have their own counters: interleaved packets are not a loss."""
    a, g = seq_packets(range(5)), seq_packets(range(100, 105), comp=154)
    rx(udp, *[p for pair in zip(a, g) for p in pair])
    assert udp.mav_loss == 0 and udp.mav_count == 10


def test_packets_of_strangers_do_not_count_as_loss(udp):
    a = seq_packets(range(4))
    rx(udp, a[0], (seq_packets([200])[0][0], B), *a[1:])
    assert udp.mav_loss == 0 and udp.mav_count == 4
