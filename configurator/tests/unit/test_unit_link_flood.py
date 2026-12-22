"""FloodGuard: whole packets, exact budget, and what is never dropped."""
import pytest

from app import link
from app.settings import SETTINGS
from test_unit_link import signed
from test_unit_vehicle_rig import M, Out, hb, pv, text, wire

T = 50.0


def raw(m):
    return bytes(m.get_msgbuf())


def att(sysid=1):
    return raw(wire(M.MAVLink_attitude_message(1, 0.1, 0.2, 0.3, 0.1, 0.1, 0.1), sysid))


def v1(msg):
    m = M.MAVLink(Out(), srcSystem=1, srcComponent=1)
    return msg.pack(m, force_mavlink1=True)


def msg_id(n, size=9, sign=False, v=2):
    """A frame with any message ID; the guard looks at the header only."""
    if v == 1:
        return bytes([0xFE, size, 0, 1, 1, n]) + bytes(size + 2)
    return bytes([0xFD, size, 1 if sign else 0, 0, 0, 1, 1, n & 255, n >> 8 & 255, n >> 16]) + bytes(size + 2 + (13 if sign else 0))


@pytest.fixture
def full():
    """The budget of this second is used up."""
    g = link.FloodGuard()
    for _i in range(link.BUDGET_PER_S):
        assert g.filter(att(), T) == att()
    return g


def test_budget_boundary(full):
    assert full.dropped == 0 and not full.active(T)
    assert full.filter(att(), T) == b"" and full.dropped == 1 and full.active(T)


@pytest.mark.parametrize("dt,passes", [(0.0, False), (0.5, False), (0.999, False), (1.0, True), (5.0, True)])
def test_new_budget_after_one_second(full, dt, passes):
    assert bool(full.filter(att(), T + dt)) is passes


@pytest.mark.parametrize("dt,shown", [(0, True), (2.99, True), (3.0, False), (100, False)])
def test_flood_is_shown_for_three_seconds(full, dt, shown):
    full.filter(att(), T)
    assert full.active(T + dt) is shown


NEVER_DROP = [
    "HEARTBEAT", "SYS_STATUS", "STATUSTEXT", "COMMAND_ACK", "PARAM_VALUE", "MISSION_COUNT", "MISSION_ITEM_INT", "MISSION_REQUEST",
    "MISSION_REQUEST_INT", "MISSION_ACK", "MISSION_CURRENT", "HOME_POSITION", "LOG_ENTRY", "LOG_DATA", "RADIO_STATUS", "AUTOPILOT_VERSION",
    "FENCE_STATUS", "MAG_CAL_PROGRESS", "MAG_CAL_REPORT", "MISSION_ITEM_REACHED"]


@pytest.mark.parametrize("sign", [False, True])
@pytest.mark.parametrize("name", NEVER_DROP)
def test_state_warnings_and_answers_are_never_dropped(full, name, sign):
    n = getattr(M, "MAVLINK_MSG_ID_" + name)
    p = msg_id(n, sign=sign)
    assert full.filter(att() + p + att(), T) == p and full.dropped == 2
    if n < 256:
        p = msg_id(n, v=1)
        assert full.filter(p, T) == p, "MAVLink 1 frame"


@pytest.mark.parametrize("name", ["ATTITUDE", "VFR_HUD", "RAW_IMU", "SERVO_OUTPUT_RAW", "NAMED_VALUE_FLOAT", "ADSB_VEHICLE"])
def test_frequent_telemetry_is_dropped(full, name):
    n = getattr(M, "MAVLINK_MSG_ID_" + name)
    assert full.filter(msg_id(n), T) == b"" and full.filter(msg_id(n, sign=True), T) == b"" and full.filter(msg_id(n, v=1), T) == b""


@pytest.mark.parametrize("n", [0x0100, 0x010000, 0x011600, 0x4D00])
def test_all_three_bytes_of_the_message_id_count(full, n):
    """0x0100 ends in 00 like HEARTBEAT: another message must not pass as one."""
    assert n not in link.KEEP and full.filter(msg_id(n), T) == b""


def test_real_frames_in_one_datagram(full):
    keep = [raw(hb()), signed(), v1(M.MAVLink_heartbeat_message(2, 3, 0, 0, 3, 3)), raw(text("warn")), raw(pv("X", 1))]
    data = b"".join(att() + k for k in keep)
    assert full.filter(data, T) == b"".join(keep) and full.dropped == len(keep)


def test_every_frame_of_a_datagram_counts():
    g = link.FloodGuard()
    out = g.filter(att() * (link.BUDGET_PER_S + 5), T)
    assert out == att() * link.BUDGET_PER_S and g.dropped == 5


@pytest.mark.parametrize("data", [b"", b"\xfd", b"\xfe", b"\xfd\x09\x00\x01\x02", b"garbage", b"\xfe\x09\x00", bytes(300), att()[:-3], b"\xff" + att()])
def test_nothing_is_changed_below_the_budget(data):
    """Pieces of packets (serial-like streams, garbage) are the parser's business."""
    g = link.FloodGuard()
    assert g.filter(data, T) == data and g.dropped == 0


@pytest.mark.parametrize("data", [b"garbage", b"\xfd\x09", b"\xfd" * 11, bytes(2000)])
def test_garbage_is_dropped_above_the_budget(full, data):
    assert full.filter(data, T) == b"" and full.dropped >= 1


def test_guard_switched_off(full):
    SETTINGS.force(flood_guard=False)
    assert full.filter(att() * 50, T) == att() * 50 and full.dropped == 0


def test_inactive_at_the_start():
    assert link.FloodGuard().active(0.0) is False
