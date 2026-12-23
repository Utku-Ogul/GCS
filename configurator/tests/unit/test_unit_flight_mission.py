"""app/flight.py — the mission protocol: upload, download and deletion of the mission, the geofence and the rally points."""
import random

import pytest

from flight_rig import GCS, Autopilot, M, MissionStore, Rig, item      # before app.flight: selects MAVLink 2
from app import safety
from app.flight import COPTER_ONLY, MISSION_COMMANDS, NAV_WITHOUT_POS, PLANE_FIELDS, PLANE_ONLY
from app.safety import NUMBERS_XY
from app.vehicle import SOURCE_COMPONENT, VehicleError

HOME = {"lat": 40.0, "lon": 30.0, "alt": 890.0}
TYPES = [0, 1, 2]


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    r.f.home = dict(HOME)
    return r


def wp(lat=40.001, lon=30.002, alt=20.0, **kw):
    return {"command": 16, "lat": lat, "lon": lon, "alt": alt, **kw}


def plan(n):
    return [wp(lat=40 + i / 1000, lon=30 - i / 1000, alt=10.0 + i) for i in range(1, n + 1)]


def lock_is_free(rig):
    free = rig.v._op_lock.acquire(blocking=False)
    if free:
        rig.v._op_lock.release()
    return free


# ------------------------------------------------------------------ upload: normal
@pytest.mark.parametrize("request_type", ["MISSION_REQUEST", "MISSION_REQUEST_INT"])
@pytest.mark.parametrize("n", [1, 2, 25])
def test_upload_puts_home_first_and_keeps_the_order(rig, request_type, n):
    s = MissionStore(rig, request_type)
    assert rig.f.upload_mission(plan(n)) == n                         # home is not counted
    got = s.items[0]
    assert [m.seq for m in got] == list(range(n + 1))
    h = got[0]
    assert (h.command, h.frame, h.x, h.y, h.z) == (16, M.MAV_FRAME_GLOBAL, 400_000_000, 300_000_000, 890)
    assert [(m.x, m.y, m.z) for m in got[1:]] == [(400_000_000 + i * 10_000, 300_000_000 - i * 10_000, 10 + i) for i in range(1, n + 1)]
    assert [m.count for m in rig.of("MISSION_COUNT")] == [n + 1]
    assert {(m.target_system, m.target_component) for m in rig.sent} == {(1, 1)}
    assert all((m.current, m.autocontinue) == (0, 1) for m in got) and lock_is_free(rig)


@pytest.mark.parametrize("lat,lon,x,y", [
    (41.0082376, 28.9783589, 410082376, 289783589), (-33.8688197, 151.2092955, -338688197, 1512092955),
    (40.6892494, -74.0445004, 406892494, -740445004), (-54.8019121, -68.3029511, -548019121, -683029511),
    (0.00000006, -0.00000006, 1, -1), (0.00000004, -0.00000004, 0, 0), (90, 180, 900000000, 1800000000), (-90, -180, -900000000, -1800000000)])
def test_coordinates_are_rounded_to_the_nearest_unit(rig, lat, lon, x, y):
    s = MissionStore(rig)
    rig.f.upload_mission([wp(lat, lon)])
    assert (s.items[0][1].x, s.items[0][1].y) == (x, y)


def test_parameters_and_command_keep_their_place(rig):
    s = MissionStore(rig)
    rig.f.upload_mission([{"command": 19, "lat": 1, "lon": 2, "alt": -4.5, "frame": 0, "p1": 1.5, "p2": -2.25, "p3": 3, "p4": 270}])
    m = s.items[0][1]
    assert (m.command, m.frame, m.param1, m.param2, m.param3, m.param4, m.z) == (19, 0, 1.5, -2.25, 3, 270, -4.5)


def test_missing_parameters_and_altitude_are_zero(rig):
    s = MissionStore(rig)
    rig.f.upload_mission([{"command": 21, "lat": 40, "lon": 30}])
    m = s.items[0][1]
    assert (m.param1, m.param2, m.param3, m.param4, m.z, m.frame) == (0, 0, 0, 0, 0, 3)


@pytest.mark.parametrize("given,sent", [(0, 0), (3, 3), (10, 10), (6, 3), (3.0, 3), (None, 3)])
def test_altitude_frame(rig, given, sent):
    """0 sea level, 3 above home, 10 above terrain; 6 is the old _INT name of 3; no frame = above home."""
    s = MissionStore(rig)
    rig.f.upload_mission([wp(**({} if given is None else {"frame": given}))])
    assert s.items[0][1].frame == sent


@pytest.mark.parametrize("given,same", [(5, 0), (11, 10)])
def test_int_alias_of_a_frame_keeps_its_altitude_reference(rig, given, same):
    s = MissionStore(rig)
    rig.f.upload_mission([wp(frame=given, alt=950)])
    assert s.items[0][1].frame == same


@pytest.mark.parametrize("home,items,expected", [
    (None, [wp(-12.5, -45.25)], (-125_000_000, -452_500_000, 0)), (None, [], (0, 0, 0)), (HOME, [], (400_000_000, 300_000_000, 890))])
def test_home_item_when_home_is_unknown_or_the_mission_is_empty(rig, home, items, expected):
    rig.f.home = home
    s = MissionStore(rig)
    assert rig.f.upload_mission(items) == len(items)
    assert len(s.items[0]) == len(items) + 1
    assert (s.items[0][0].x, s.items[0][0].y, s.items[0][0].z) == expected


@pytest.mark.parametrize("mt,frame,frame2", [(1, 0, 0), (2, 10, 3)])
def test_fence_and_rally_have_no_home_item_and_their_own_frame(rig, mt, frame, frame2):
    s = MissionStore(rig)
    items = [{"command": 5001, "lat": -1.5, "lon": 2.5, "alt": 15, "p1": 3, "frame": 10}, {"command": 5001, "lat": 3, "lon": -4, "p1": 3}]
    assert rig.f.upload_mission(items, mt) == 2
    assert [(m.command, m.frame, m.x, m.y, m.z, m.param1, m.mission_type) for m in s.items[mt]] == [
        (5001, frame, -15_000_000, 25_000_000, 15, 3, mt), (5001, frame2, 30_000_000, -40_000_000, 0, 3, mt)]
    assert {m.mission_type for m in rig.sent} == {mt}
    assert s.items[0] == []


@pytest.mark.parametrize("mt", [1, 2])
def test_empty_fence_or_rally_upload(rig, mt):
    s = MissionStore(rig)
    s.items[mt] = [item(0, mt=mt)]
    assert rig.f.upload_mission([], mt) == 0
    assert s.items[mt] == [] and rig.sent[0].count == 0


@pytest.mark.parametrize("mt", TYPES)
def test_the_given_list_is_not_changed(rig, mt):
    MissionStore(rig)
    items = [wp(frame=6)]
    rig.f.upload_mission(items, mt)
    assert items == [wp(frame=6)]


@pytest.mark.parametrize("ok,sent", [({"command": 20}, (20, 0, 0, 0)), ({"command": 22, "alt": 10}, (22, 0, 0, 10)), ({"command": 183, "p1": 9}, (183, 0, 0, 0))])
def test_items_that_need_no_position_can_leave_it_out(rig, ok, sent):
    s = MissionStore(rig)
    items = [wp(), ok]
    safety.check_mission(items, HOME)                                # does not raise
    assert rig.f.upload_mission(items) == 2
    m = s.items[0][2]
    assert (m.command, m.x, m.y, m.z) == sent


NAN, INF = float("nan"), float("inf")
BAD_FIELDS = [{k: v} for k in ("lat", "lon", "alt", "p1", "p2", "p3", "p4", "command") for v in (None, NAN, INF, -INF, "1", True, [1], 1e39)] + [
    {"command": -1}, {"command": 65536}, {"command": 16.5}, {"lat": 90.0000001}, {"lat": -91}, {"lon": 180.1}, {"lon": -181}]


@pytest.mark.parametrize("bad", BAD_FIELDS, ids=str)
@pytest.mark.parametrize("mt", TYPES)
def test_bad_item_is_refused_before_anything_is_sent(rig, mt, bad):
    """MISSION_COUNT already shortens the mission on the vehicle; an error after it would leave half a mission."""
    with pytest.raises(VehicleError, match="Item 2:"):
        rig.f.upload_mission([wp(), wp(**bad)], mt)
    assert rig.sent == [] and lock_is_free(rig)


@pytest.mark.parametrize("missing", ["command", "lat", "lon"])
@pytest.mark.parametrize("mt", TYPES)
def test_item_without_a_needed_field_is_refused_before_anything_is_sent(rig, mt, missing):
    bad = wp()
    del bad[missing]
    with pytest.raises(VehicleError, match=f"Item 1: {missing}"):
        rig.f.upload_mission([bad], mt)
    assert rig.sent == []


@pytest.mark.parametrize("frame", [1, 2, 4, 7, 8, 9, 12, 21, -1, 3.5, None, "3", True, NAN])
def test_unknown_altitude_reference_is_refused(rig, frame):
    with pytest.raises(VehicleError, match="Item 1:"):
        rig.f.upload_mission([wp(frame=frame)])
    assert rig.sent == []


# ------------------------------------------------------------------ upload: disturbed link
def test_lost_count_is_sent_again(rig):
    lost = []
    s = MissionStore(rig, drop=lambda m: m.get_type() == "MISSION_COUNT" and len(lost) < 2 and not lost.append(m))
    assert rig.f.upload_mission(plan(3)) == 3
    assert len(s.items[0]) == 4 and [m.count for m in rig.of("MISSION_COUNT")] == [4, 4, 4]


@pytest.mark.parametrize("mt", TYPES)
def test_every_item_lost_once(rig, mt):
    seen = set()
    s = MissionStore(rig, drop=lambda m: m.get_type() == "MISSION_ITEM_INT" and m.seq not in seen and not seen.add(m.seq))
    assert rig.f.upload_mission(plan(4), mt) == 4
    assert [m.seq for m in s.items[mt]] == list(range(5 if mt == 0 else 4))


def test_every_request_lost_once(rig):
    seen = set()
    s = MissionStore(rig, mute=lambda n, f: n == "MISSION_REQUEST" and f["seq"] not in seen and not seen.add(f["seq"]))
    assert rig.f.upload_mission(plan(4)) == 4 and len(s.items[0]) == 5


def script(rig, *messages):
    """Sends a fixed list of (name, fields) one after the other as soon as the count has arrived."""
    def on_send(m):
        if m.get_type() == "MISSION_COUNT" and not on_send.done:
            on_send.done = True
            for i, (name, fields) in enumerate(messages):
                rig.reply(name, 0.01 * (i + 1), **{"target_system": GCS, **fields})
    on_send.done = False
    rig.on_send = on_send


REQ = "MISSION_REQUEST_INT"
OK = ("MISSION_ACK", {"type": 0})


def test_repeated_and_out_of_order_requests_get_the_item_they_ask_for(rig):
    order = [0, 0, 2, 1, 1, 2, 0]
    script(rig, *[(REQ, {"seq": q}) for q in order], OK)
    assert rig.f.upload_mission(plan(2)) == 2
    sent = rig.of("MISSION_ITEM_INT")
    assert [m.seq for m in sent] == order
    assert {(m.seq, m.z) for m in sent} == {(0, 890), (1, 11), (2, 12)}


@pytest.mark.parametrize("seq", [3, 4, 65535])
def test_request_outside_the_mission_is_not_answered(rig, seq):
    script(rig, (REQ, {"seq": seq}), (REQ, {"seq": 0}), (REQ, {"seq": 1}), (REQ, {"seq": 2}), OK)
    assert rig.f.upload_mission(plan(2)) == 2
    assert [m.seq for m in rig.of("MISSION_ITEM_INT")] == [0, 1, 2]


@pytest.mark.parametrize("mt", TYPES)
def test_messages_of_another_mission_type_are_ignored(rig, mt):
    other = (mt + 1) % 3
    n = 1 if mt else 2
    script(rig, ("MISSION_ACK", {"type": 0, "mission_type": other}), (REQ, {"seq": 0, "mission_type": other}),
           ("MISSION_ACK", {"type": 4, "mission_type": other}),
           *[(REQ, {"seq": i, "mission_type": mt}) for i in range(n)], ("MISSION_ACK", {"type": 0, "mission_type": mt}))
    assert rig.f.upload_mission(plan(1), mt) == 1
    assert [(m.seq, m.mission_type) for m in rig.of("MISSION_ITEM_INT")] == [(i, mt) for i in range(n)]


@pytest.mark.parametrize("target", [255, 1, 0])
def test_mission_traffic_of_another_ground_station_is_ignored(rig, target):
    script(rig, (REQ, {"seq": 1, "target_system": target}), ("MISSION_ACK", {"type": 1, "target_system": target}),
           (REQ, {"seq": 0}), (REQ, {"seq": 1}), OK)
    assert rig.f.upload_mission(plan(1)) == 1
    assert [m.seq for m in rig.of("MISSION_ITEM_INT")] == [0, 1]


@pytest.mark.parametrize("asked", [0, 1, 2])
def test_a_transfer_that_stops_leaves_a_mission_that_is_not_started(rig, asked):
    """ArduPilot cuts the old mission at the first message and overwrites it item by item: "Start mission" flew the mixture."""
    Autopilot(rig, 4, False)
    fly, n = rig.on_send, [0]

    def dies(m):
        if m.get_type() == "MISSION_COUNT" and asked and not n[0]:
            rig.reply("MISSION_REQUEST_INT", target_system=GCS, target_component=SOURCE_COMPONENT, seq=0)
        elif m.get_type() == "MISSION_ITEM_INT":
            n[0] += 1
            if n[0] < asked:
                rig.reply("MISSION_REQUEST_INT", target_system=GCS, target_component=SOURCE_COMPONENT, seq=n[0])
        else:
            fly(m)
    rig.on_send = dies
    with pytest.raises(VehicleError, match="mixture"):
        rig.f.upload_mission(plan(5))
    assert rig.f.state(False)["mission"]["broken"]
    rig.sent.clear()
    with pytest.raises(VehicleError, match="write the mission again"):
        rig.f.start_mission()
    assert rig.sent == []


@pytest.mark.parametrize("how", ["written", "deleted"])
def test_after_a_whole_transfer_it_can_be_started_again(rig, how):
    MissionStore(rig)
    rig.f.mission_broken = True
    rig.f.upload_mission(plan(2)) if how == "written" else rig.f.clear_mission()
    assert not rig.f.state(False)["mission"]["broken"]


def test_half_a_mission_is_remembered_after_a_reconnect(rig):
    """The link that lost the transfer is often the one the operator then closes and opens again; the vehicle still has the mixture."""
    rig.feed("AUTOPILOT_VERSION", uid=7, uid2=[0] * 18)
    rig.f.mission_broken = True
    rig.f.reset()
    assert rig.f.mission_broken                   # same system ID, the serial number has not come yet
    rig.feed("AUTOPILOT_VERSION", uid=8, uid2=[0] * 18)
    assert not rig.f.mission_broken               # another vehicle with this ID
    rig.f.reset()
    rig.feed("AUTOPILOT_VERSION", uid=7, uid2=[0] * 18)
    assert rig.f.mission_broken
    MissionStore(rig)
    rig.f.upload_mission(plan(2))
    rig.f.reset()
    assert not rig.f.mission_broken


def test_a_mission_that_is_refused_at_once_leaves_the_old_one(rig):
    rig.on_send = lambda m: rig.reply("MISSION_ACK", target_system=GCS, target_component=SOURCE_COMPONENT, type=4)
    with pytest.raises(VehicleError, match="refused"):
        rig.f.upload_mission(plan(2))
    assert not rig.f.state(False)["mission"]["broken"]


def test_messages_from_before_the_upload_are_forgotten(rig):
    rig.feed("MISSION_ACK", type=0, target_system=GCS)
    rig.feed(REQ, seq=1, target_system=GCS)
    s = MissionStore(rig)
    assert rig.f.upload_mission(plan(2)) == 2 and len(s.items[0]) == 3
    assert [m.seq for m in rig.of("MISSION_ITEM_INT")] == [0, 1, 2]


@pytest.mark.parametrize("after", [0, 1, 2])
@pytest.mark.parametrize("nack,name", [(1, "ERROR"), (2, "UNSUPPORTED_FRAME"), (3, "UNSUPPORTED"), (4, "NO_SPACE"), (5, "INVALID"),
                                       (10, "INVALID_PARAM5_X"), (13, "INVALID_SEQUENCE"), (14, "DENIED"), (15, "OPERATION_CANCELLED")])
def test_refusal_at_any_moment_is_an_error(rig, after, nack, name):
    script(rig, *[(REQ, {"seq": i}) for i in range(after)], ("MISSION_ACK", {"type": nack}))
    with pytest.raises(VehicleError, match=f"refused the mission: MAV_MISSION_{name}$"):
        rig.f.upload_mission(plan(2))
    assert len(rig.of("MISSION_COUNT")) == 1 and len(rig.of("MISSION_ITEM_INT")) == after and lock_is_free(rig)


@pytest.mark.parametrize("mt,what", [(0, "the mission"), (1, "the geofence"), (2, "the rally points")])
def test_refusal_names_what_was_refused(rig, mt, what):
    script(rig, ("MISSION_ACK", {"type": 4, "mission_type": mt}))
    with pytest.raises(VehicleError, match=f"refused {what}:"):
        rig.f.upload_mission(plan(1), mt)


def test_unknown_mission_result_is_a_refusal(rig):
    script(rig, ("MISSION_ACK", {"type": 77}))
    with pytest.raises(VehicleError):
        rig.f.upload_mission(plan(1))


@pytest.mark.parametrize("asked", [0, 1, 2])
def test_accepted_before_the_last_item_was_asked_for_is_not_success(rig, asked):
    script(rig, *[(REQ, {"seq": i}) for i in range(asked)], OK)
    with pytest.raises(VehicleError):
        rig.f.upload_mission(plan(2))


@pytest.mark.parametrize("n", [1, 30])
def test_silent_vehicle_ends_in_an_error(rig, n):
    start = rig.now
    with pytest.raises(VehicleError, match="timed out"):
        rig.f.upload_mission(plan(n))
    assert 10 <= rig.now - start <= 10 + n + 1 + 2                   # more time for a longer mission, plus one last wait
    assert len(rig.of("MISSION_COUNT")) >= 5 and not rig.of("MISSION_ITEM_INT") and lock_is_free(rig)


def test_link_lost_half_way_is_an_error_and_the_count_is_not_repeated(rig):
    """A second count would make the vehicle start again and drop what it already has."""
    script(rig, (REQ, {"seq": 0}), (REQ, {"seq": 1}))
    with pytest.raises(VehicleError, match="timed out"):
        rig.f.upload_mission(plan(5))
    assert len(rig.of("MISSION_COUNT")) == 1 and lock_is_free(rig)


def test_lost_final_acknowledgement_does_not_hang(rig):
    """The vehicle has every item and asks for nothing more. Whether they are right is decided by reading them back (API: "verified")."""
    s = MissionStore(rig, mute=lambda n, f: n == "MISSION_ACK")
    start = rig.now
    assert rig.f.upload_mission(plan(2)) == 2 and len(s.items[0]) == 3 and rig.now - start < 10


def test_an_item_that_arrived_twice_does_not_end_the_upload(rig):
    """ArduPilot answers INVALID_SEQUENCE to it and goes on (seen in SITL over a link that loses 10 % of the packets)."""
    script(rig, (REQ, {"seq": 0}), ("MISSION_ACK", {"type": 13}), (REQ, {"seq": 1}), (REQ, {"seq": 2}), ("MISSION_ACK", {"type": 0}))
    assert rig.f.upload_mission(plan(2)) == 2


@pytest.mark.parametrize("seed", range(5))
def test_mission_survives_a_radio_that_loses_a_third(rig, seed):
    rnd = random.Random(seed)
    s = MissionStore(rig, drop=lambda m: rnd.random() < 0.3, mute=lambda n, f: rnd.random() < 0.3)
    assert rig.f.upload_mission(plan(40)) == 40 and len(s.items[0]) == 41
    assert len(rig.f.download_mission()["items"]) == 40


@pytest.mark.parametrize("jump", [3600, -3600])
def test_system_clock_jump_during_the_upload(rig, jump):
    if jump > 0:
        s = MissionStore(rig)
        rig.later(0.025, lambda: setattr(rig, "wall_offset", rig.wall_offset + jump))
        assert rig.f.upload_mission(plan(10)) == 10 and len(s.items[0]) == 11
    else:
        rig.later(1, lambda: setattr(rig, "wall_offset", rig.wall_offset + jump))
        start = rig.now
        with pytest.raises(VehicleError):
            rig.f.upload_mission(plan(1))
        assert rig.now - start < 60


# ------------------------------------------------------------------ download
def test_download_separates_home_and_scales(rig):
    s = MissionStore(rig)
    s.items[0] = [item(0, 16, 0, 40.5, 30.25, 890), item(1, 22, 3, 0, 0, 10), item(2, 19, 10, -33.8688197, -74.0445004, 42.5, (5, -1.5, 3, 270))]
    r = rig.f.download_mission()
    assert r["home"]["lat"] == 40.5 and r["home"]["lon"] == 30.25 and r["home"]["alt"] == 890
    assert [i["seq"] for i in r["items"]] == [1, 2]
    assert r["items"][1] == {"seq": 2, "command": 19, "frame": 10, "p1": 5, "p2": -1.5, "p3": 3, "p4": 270,
                             "lat": pytest.approx(-33.8688197, abs=1e-9), "lon": pytest.approx(-74.0445004, abs=1e-9), "alt": 42.5}
    assert [m.seq for m in rig.of("MISSION_REQUEST_INT")] == [0, 1, 2]
    assert s.download_acks == [(0, 0)] and rig.sent[-1].get_type() == "MISSION_ACK" and lock_is_free(rig)


@pytest.mark.parametrize("mt", TYPES)
def test_empty_download(rig, mt):
    s = MissionStore(rig)
    assert rig.f.download_mission(mt) == ({"items": []} if mt else {"home": None, "items": []})
    assert not rig.of("MISSION_REQUEST_INT") and s.download_acks == [(0, mt)]


def test_only_home_on_the_vehicle(rig):
    MissionStore(rig).items[0] = [item(0)]
    r = rig.f.download_mission()
    assert r["items"] == [] and r["home"]["seq"] == 0


@pytest.mark.parametrize("mt", [1, 2])
def test_download_of_fence_and_rally_keeps_the_first_item(rig, mt):
    s = MissionStore(rig)
    s.items[mt] = [item(i, 5001, 0, 40 + i, -30, 0, (3, 0, 0, 0), mt) for i in range(3)]
    s.items[0] = [item(0)]
    r = rig.f.download_mission(mt)
    assert [(i["lat"], i["lon"], i["p1"]) for i in r["items"]] == [(40, -30, 3), (41, -30, 3), (42, -30, 3)] and "home" not in r
    assert {m.mission_type for m in rig.sent} == {mt} and s.download_acks == [(0, mt)]


@pytest.mark.parametrize("mt", TYPES)
def test_upload_then_download_gives_the_same_items(rig, mt):
    MissionStore(rig)
    items = [wp(-33.8688197 + i / 1e4, 151.2092955 - i / 1e4, 10.5 + i, p1=i, p4=1.25) for i in range(12)]
    rig.f.upload_mission(items, mt)
    back = rig.f.download_mission(mt)["items"]
    assert [(b["command"], b["p1"], b["p4"], b["alt"]) for b in back] == [(16, i["p1"], 1.25, i["alt"]) for i in items]
    for a, b in zip(items, back, strict=True):
        assert b["lat"] == pytest.approx(a["lat"], abs=5.1e-8) and b["lon"] == pytest.approx(a["lon"], abs=5.1e-8)


def test_download_survives_every_message_lost_once(rig):
    seen = set()
    s = MissionStore(rig, mute=lambda n, f: (n, f.get("seq")) not in seen and not seen.add((n, f.get("seq"))))
    s.items[0] = [item(i, alt=i) for i in range(4)]
    assert [i["alt"] for i in rig.f.download_mission()["items"]] == [1, 2, 3]
    assert [m.seq for m in rig.of("MISSION_REQUEST_INT")] == [0, 0, 1, 1, 2, 2, 3, 3] and len(rig.of("MISSION_REQUEST_LIST")) == 2


def test_count_never_arrives(rig):
    start = rig.now
    with pytest.raises(VehicleError, match="count"):
        rig.f.download_mission()
    assert len(rig.of("MISSION_REQUEST_LIST")) == 8 and rig.now - start == pytest.approx(8) and lock_is_free(rig)
    assert not rig.of("MISSION_REQUEST_INT", "MISSION_ACK")


def test_late_acceptance_does_not_end_a_running_upload(rig):
    script(rig, OK, (REQ, {"seq": 0}), OK, (REQ, {"seq": 1}), (REQ, {"seq": 2}), OK)
    assert rig.f.upload_mission(plan(2)) == 2
    assert [m.seq for m in rig.of("MISSION_ITEM_INT")] == [0, 1, 2]


def test_missing_item_gives_no_partial_mission(rig):
    s = MissionStore(rig, mute=lambda n, f: n == "MISSION_ITEM_INT" and f["seq"] == 2)
    s.items[0] = [item(i) for i in range(4)]
    with pytest.raises(VehicleError, match="item 2 "):
        rig.f.download_mission()
    assert [m.seq for m in rig.of("MISSION_REQUEST_INT")] == [0, 1, *[2] * 10]
    assert s.download_acks == [] and lock_is_free(rig)


def test_slow_link_with_duplicate_answers_does_not_shift_the_items(rig):
    """The answer needs longer than the timeout: every item arrives twice, the second copy during the next request."""
    items = [item(i, alt=100 + i) for i in range(5)]

    def on_send(m):
        if m.get_type() == "MISSION_REQUEST_LIST":
            rig.reply("MISSION_COUNT", count=5, target_system=GCS)
        elif m.get_type() == "MISSION_REQUEST_INT":
            i = items[m.seq]
            rig.reply("MISSION_ITEM_INT", 1.6, seq=i.seq, command=16, z=i.z, target_system=GCS)
    rig.on_send = on_send
    r = rig.f.download_mission()
    assert [(i["seq"], i["alt"]) for i in r["items"]] == [(1, 101), (2, 102), (3, 103), (4, 104)] and r["home"]["alt"] == 100


@pytest.mark.parametrize("bad", [{"mission_type": 1}, {"target_system": 255}, {"seq": 2}])
def test_foreign_item_is_not_taken_into_the_mission(rig, bad):
    def on_send(m):
        if m.get_type() == "MISSION_REQUEST_LIST":
            rig.reply("MISSION_COUNT", 0.01, count=9, target_system=GCS, mission_type=2)
            rig.reply("MISSION_COUNT", 0.02, count=1, target_system=GCS)
        elif m.get_type() == "MISSION_REQUEST_INT":
            rig.reply("MISSION_ITEM_INT", 0.01, **{"seq": 0, "z": 666, "target_system": GCS, **bad})
            rig.reply("MISSION_ITEM_INT", 0.02, seq=0, z=5, target_system=GCS)
    rig.on_send = on_send
    r = rig.f.download_mission()
    assert r["home"]["alt"] == 5 and r["items"] == []


# ------------------------------------------------------------------ clear
@pytest.mark.parametrize("mt", TYPES)
def test_clear_deletes_only_its_own_type(rig, mt):
    s = MissionStore(rig)
    s.items = {k: [item(0, mt=k)] for k in TYPES}
    rig.f.clear_mission(mt)
    (m,) = rig.sent
    assert (m.get_type(), m.target_system, m.target_component, m.mission_type) == ("MISSION_CLEAR_ALL", 1, 1, mt)
    assert [len(s.items[k]) for k in TYPES] == [int(k != mt) for k in TYPES] and lock_is_free(rig)


@pytest.mark.parametrize("ack", [None, {"mission_type": 1}, {"target_system": 255}, {"sys": 2}])
def test_clear_without_our_confirmation_is_an_error(rig, ack):
    rig.feed("MISSION_ACK", type=0, target_system=GCS)                # an old one
    if ack:
        rig.on_send = lambda m: rig.reply("MISSION_ACK", **{"target_system": GCS, **ack})
    start = rig.now
    with pytest.raises(VehicleError, match="confirmation"):
        rig.f.clear_mission()
    assert rig.now - start == pytest.approx(3) and lock_is_free(rig)


@pytest.mark.parametrize("mt", TYPES)
@pytest.mark.parametrize("nack", [1, 14])
def test_refused_deletion_is_an_error(rig, mt, nack):
    rig.on_send = lambda m: rig.reply("MISSION_ACK", type=nack, mission_type=mt, target_system=GCS)
    with pytest.raises(VehicleError, match="did not delete"):
        rig.f.clear_mission(mt)


# ------------------------------------------------------------------ one operation at a time
@pytest.mark.parametrize("call", [lambda f: f.upload_mission(plan(1)), lambda f: f.download_mission(), lambda f: f.clear_mission()],
                         ids=["upload", "download", "clear"])
def test_mission_transfer_holds_the_operation_lock(rig, call):
    """Parameters and missions must not be transferred at the same time."""
    s = MissionStore(rig)
    s.items[0] = [item(0)]
    held = []

    def on_send(m):
        held.append(not lock_is_free(rig))
        s(m)
    rig.on_send = on_send
    call(rig.f)
    assert held and all(held) and lock_is_free(rig)


# ------------------------------------------------------------------ command table
@pytest.mark.parametrize("cmd", MISSION_COMMANDS)
def test_command_table_matches_the_mavlink_names(cmd):
    name, params, _pos = MISSION_COMMANDS[cmd]
    full = M.enums["MAV_CMD"][cmd].name.removeprefix("MAV_CMD_")
    assert name in (full, full.removeprefix("NAV_")) or (cmd, name) in {(203, "DO_DIGICAM_CONTROL"), (201, "DO_SET_ROI")}
    assert set(params) <= {"p1", "p2", "p3", "p4"} | ({"p5"} if cmd in NUMBERS_XY else set())


def test_fields_of_a_plane_belong_to_commands_of_the_list():
    assert set(PLANE_FIELDS) <= set(MISSION_COMMANDS) and COPTER_ONLY | PLANE_ONLY <= set(MISSION_COMMANDS) and not COPTER_ONLY & PLANE_ONLY


def test_commands_without_a_position():
    assert {20, 93, 112, 177, 178, 183} <= NAV_WITHOUT_POS and not NAV_WITHOUT_POS & {16, 17, 18, 19, 21, 22, 31, 82, 94, 179, 201}
