"""Mission, geofence and rally points: the list the aircraft receives, the read-back, and every refusal."""
import pytest

from test_unit_api_support import (H, HOME, M, PARAMS, VEHICLE, clean, client, clock, connect, item, need_confirm, post, refusal, seen)  # noqa: F401

from app.link import SOURCE_COMPONENT
from app.flight import FLIGHT

URL, FENCE, RALLY = "/api/flight/mission", "/api/flight/fence", "/api/flight/rally"
M_LAT = 1 / 111_194.93


def raw(c, path, text):
    return c.post(path, content=text, headers={**seen(), "Content-Type": "application/json"})


def uploaded(v, mt=0):
    return [(m.seq, m.frame, m.command, m.x, m.y, m.z) for m in v.got("MISSION_ITEM_INT") if m.mission_type == mt]


def changed(m, **kw):
    """The message as the vehicle stored it, with some fields different."""
    fields = {n: getattr(m, n) for n in m.fieldnames} | kw
    return type(m)(**fields)


# ------------------------------------------------------------------ mission upload
def test_mission_reaches_the_vehicle_exactly(client, connect):
    v = connect()
    items = [item(22, 0, 0, 10), item(16, 40.0012345, 30.0023456, 25.5, p1=3, p4=90, frame=3), item(178, 0, 0, 0, p1=1, p2=7.5, p3=-1),
             item(82, -40.5, -30.5, 950, frame=0), item(21, 40.001, 30.002, 0)]
    r = post(client, URL, {"items": items, "confirm": True})
    assert r.status_code == 200 and r.json()["result"] == 5 and r.json()["verified"] is True
    assert v.got("MISSION_COUNT")[0].count == 6
    assert uploaded(v) == [(0, 0, 16, 400000000, 300000000, 938), (1, 3, 22, 0, 0, 10), (2, 3, 16, 400012345, 300023456, 25.5), (3, 3, 178, 0, 0, 0),
                           (4, 0, 82, -405000000, -305000000, 950), (5, 3, 21, 400010000, 300020000, 0)]
    m = v.got("MISSION_ITEM_INT")
    assert (m[2].param1, m[2].param4, m[3].param1, m[3].param2, m[3].param3) == (3, 90, 1, 7.5, -1)
    assert all(x.autocontinue == 1 and (x.target_system, x.target_component) == (1, 1) for x in m)


def test_mission_is_remembered_for_observers(client, connect):
    connect()
    post(client, URL, {"items": [item()]})
    assert [i["command"] for i in FLIGHT.last_mission["items"]] == [16] and FLIGHT.last_mission["home"]["lat"] == HOME[0]


def test_mission_without_home_uses_the_first_point_as_placeholder(client, connect):
    v = connect(home=None)
    assert post(client, URL, {"items": [item()]}).status_code == 200
    assert uploaded(v)[0][:5] == (0, 0, 16, 400010000, 300010000)


BAD_ITEMS = {
    "lat 90.1": item(lat=90.1), "lat -90.1": item(lat=-90.1), "lon 180.1": item(lon=180.1), "lon -181": item(lon=-181), "0,0": item(lat=0, lon=0),
    "no position": {"command": 16, "alt": 20}, "alt < 0": item(alt=-1), "alt < 0 terrain": item(alt=-1, frame=10), "roi 0,0": item(201, 0, 0, 0),
    "takeoff outside": item(22, 95, 30), "text": item(lat="north"), "None": item(lon=None), "list": item(alt=[1]), "command text": item("land"),
    "command None": item(None), "frame text": item(frame="relative")}


@pytest.mark.parametrize("bad", BAD_ITEMS)
@pytest.mark.parametrize("confirm", [False, True])
def test_mission_item_refused(client, connect, bad, confirm):
    v = connect()
    r = post(client, URL, {"items": [item(22, 0, 0, 10), BAD_ITEMS[bad]], "confirm": confirm})
    assert refusal(r, 422) and "2" in r.json()["detail"]["msg"] and v.sent == []


@pytest.mark.parametrize("field", ["lat", "lon", "alt", "p1", "p2", "p3", "p4"])
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_mission_with_nan(client, connect, field, value):
    v = connect()
    text = '{"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20, "p1": 0, "p2": 0, "p3": 0, "p4": 0}'
    text = text[:text.index(f'"{field}": ')] + f'"{field}": {value}' + text[text.index(f'"{field}": '):].lstrip(f'"{field}: 0123456789.')
    assert refusal(raw(client, URL, f'{{"items": [{text}], "confirm": true}}'), 422) and v.sent == []


@pytest.mark.parametrize("body", [{}, {"items": None}, {"items": {}}, {"items": [1]}, {"items": [None]}, {"items": [[]]}, {"items": [item()], "confirm": 1}])
def test_mission_with_wrong_types(client, connect, body):
    v = connect()
    assert post(client, URL, body).status_code == 422 and v.sent == []


@pytest.mark.parametrize("count,code", [(0, 422), (1, 200), (700, 200), (701, 422)])
def test_mission_length(client, connect, count, code):
    v = connect()
    r = post(client, URL, {"items": [item()] * count, "confirm": True})
    assert r.status_code == code and len(v.got("MISSION_ITEM_INT")) == (count + 1 if code == 200 else 0)


ALT = {**PARAMS, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 1.0, "FENCE_ALT_MAX": 60.0}


@pytest.mark.parametrize("params,it,ask", [
    (PARAMS, item(alt=500), False), (PARAMS, item(alt=501), True), (ALT, item(alt=60), False), (ALT, item(alt=61), True), (ALT, item(alt=61, frame=10), True),
    ({**ALT, "FENCE_ENABLE": 0.0}, item(alt=61), False), ({**ALT, "FENCE_TYPE": 2.0}, item(alt=61), False), (ALT, item(alt=950, frame=0), False),
    (PARAMS, item(lat=40 + 4999 * M_LAT, lon=30), False), (PARAMS, item(lat=40 + 5001 * M_LAT, lon=30), True), (PARAMS, item(178, 0, 0, 900), False)])
def test_mission_limits(client, connect, params, it, ask):
    v = connect(params=params)
    r = post(client, URL, {"items": [it]})
    if ask:
        assert need_confirm(r) and v.sent == []
        r = post(client, URL, {"items": [it], "confirm": True})
    warnings = [w for w in r.json()["warnings"] if "terrain" not in w]
    assert r.status_code == 200 and len(warnings) == ask and len(uploaded(v)) == 2


CIRCLE = {**PARAMS, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 7.0, "FENCE_ALT_MAX": 60.0, "FENCE_RADIUS": 300.0}


@pytest.mark.parametrize("params,north,ask", [(CIRCLE, 299, False), (CIRCLE, 301, True), ({**CIRCLE, "FENCE_ENABLE": 0.0}, 301, False),
                                              ({**CIRCLE, "FENCE_TYPE": 5.0}, 301, False), ({**CIRCLE, "FENCE_RADIUS": float("nan")}, 301, False)])
def test_mission_and_target_outside_the_circle_fence(client, connect, params, north, ask):
    v = connect(params=params, mode="GUIDED", armed=True, alt=20)
    there = {"lat": 40 + north * M_LAT, "lon": 30.0}
    for url, body in ((URL, {"items": [item(**there)]}), ("/api/flight/goto", {**there, "alt": 20.0})):
        v.sent.clear()
        r = post(client, url, body)
        if ask:
            assert need_confirm(r) and "OUTSIDE the circle fence" in r.text and v.sent == []
            r = post(client, url, {**body, "confirm": True})
        assert r.status_code == 200 and v.sent, r.text


def test_every_question_is_shown_before_the_one_yes(client, connect):
    v = connect(mode="AUTO", armed=True, params=ALT)
    items = [item(alt=61), item(lat=40 + 5001 * M_LAT, lon=30), item(frame=0, alt=-50)]
    r = post(client, URL, {"items": items})
    text = r.json()["detail"]["msg"]
    assert need_confirm(r) and v.sent == []
    assert all(x in text for x in ("Item 1: altitude 61", "Item 2 is 5.0 km", "BELOW home", "flying an AUTO mission")), text


@pytest.mark.parametrize("params,ok", [({"TERRAIN_ENABLE": 0.0}, False), ({"TERRAIN_ENABLE": 1.0}, True), ({"TERRAIN_ENABLE": 0.0, "RNGFND1_TYPE": 1.0}, True), ({}, True)])
def test_terrain_altitude_needs_terrain_data(client, connect, params, ok):
    v = connect(params={**PARAMS, **params})
    r = post(client, URL, {"items": [item(frame=10)], "confirm": True})
    assert r.status_code == 200 and uploaded(v)[1][1] == 10 if ok else refusal(r, 422) and v.sent == []


@pytest.mark.parametrize("params,ask", [({"TERRAIN_ENABLE": 1.0}, True), ({}, True), ({"TERRAIN_ENABLE": 1.0, "RNGFND1_TYPE": 1.0}, False)])
def test_terrain_altitude_asks_when_only_a_map_could_give_the_ground_height(client, connect, params, ask):
    v = connect(params={**PARAMS, **params})
    items = [item(frame=10), item(frame=10)]
    r = post(client, URL, {"items": items})
    if ask:
        assert need_confirm(r) and v.sent == []
        r = post(client, URL, {"items": items, "confirm": True})
    assert r.status_code == 200 and len(r.json()["warnings"]) == ask


@pytest.mark.parametrize("mode,armed,ask", [("AUTO", True, True), ("AUTO", False, False), ("LOITER", True, False)])
def test_changing_the_mission_that_is_being_flown(client, connect, mode, armed, ask):
    v = connect(mode=mode, armed=armed)
    for send in (lambda c: post(client, URL, {"items": [item()], "confirm": c}), lambda c: client.delete(URL + "?confirm=" + str(c).lower(), headers=H)):
        v.sent.clear()
        r = send(False)
        assert need_confirm(r) and v.sent == [] if ask else r.status_code == 200
        assert send(True).status_code == 200 and v.sent


def test_a_shorter_mission_than_the_item_being_flown(client, connect):
    """The copter finished its leg, hovered in AUTO and never flew the new points; the page said "written and verified"."""
    v = connect(mode="AUTO", armed=True, alt=20)
    v.reply("mission_current", 4, 6, 3, 0)
    r = post(client, URL, {"items": [item(), item()]})
    assert need_confirm(r) and "flying item 4" in r.text and "wait in AUTO" in r.text and v.sent == []
    r = post(client, URL, {"items": [item(), item()], "confirm": True})
    assert any("Restart mission" in w for w in r.json()["warnings"])
    assert not any("item 4" in w for w in post(client, URL, {"items": [item()] * 4, "confirm": True}).json()["warnings"])


# ---- commands without a position, and commands that are not in the list
@pytest.mark.parametrize("cmd", [17, 18, 19, 21, 31, 85, 94])
def test_a_command_where_the_vehicle_is_asks(client, connect, cmd):
    v = connect()
    r = post(client, URL, {"items": [item(22, 0, 0, 10), item(cmd, 0, 0, 0)]})
    assert need_confirm(r) and "Item 2 has no position" in r.text and v.sent == []
    r = post(client, URL, {"items": [item(22, 0, 0, 10), item(cmd, 0, 0, 0)], "confirm": True})
    assert r.status_code == 200 and r.json()["verified"] is True and uploaded(v)[-1][2:] == (cmd, 0, 0, 0)


@pytest.mark.parametrize("cmd", [84, 188, 189, 207, 208, 212, 218, 223, 3000, 191, 210, 222, 42600, 530])
def test_a_mission_read_from_the_vehicle_can_be_written_back(client, connect, cmd):
    """Each time "Item 2 has no position", nothing was sent, and the table had no way round it."""
    v = connect()
    v.store = lambda mt, items: [changed(m, z=0.0) if m.command == cmd else m for m in items]          # ArduPilot keeps no altitude for most of them
    r = post(client, URL, {"items": [item(22, 0, 0, 10), item(cmd, 0, 0, 0 if cmd in (84, 188, 189, 191) else 30, p1=1)]})
    assert r.status_code == 200 and r.json()["verified"] is True and r.json()["warnings"] == [] and uploaded(v)[-1][2] == cmd


def test_a_photo_is_a_number_and_no_position(client, connect):
    """Multiplied by 1e7 the vehicle kept 128 instead of 1 and took no photo; the page said "verified"."""
    v = connect()
    r = post(client, URL, {"items": [item(), item(203, 1, 7, 0)]})
    assert r.json()["verified"] is True and r.json()["warnings"] == [] and uploaded(v)[-1][2:5] == (203, 1, 7)
    back = client.get(URL, headers=H).json()["result"]["items"][-1]
    assert (back["command"], back["lat"], back["lon"]) == (203, 1, 7)
    v.store = lambda mt, items: [changed(m, x=0) if m.command == 203 else m for m in items]
    assert post(client, URL, {"items": [item(), item(203, 1, 7, 0)]}).json()["verified"] is False


def test_a_photo_command_that_takes_none_asks(client, connect):
    connect()
    r = post(client, URL, {"items": [item(), item(203, 0, 0, 0)]})
    assert need_confirm(r) and "takes NO photo" in r.text
    assert post(client, URL, {"items": [item(), item(203, 0, 0, 0, p2=3)]}).status_code == 200              # zoom


def test_distances_of_a_plane_waypoint_are_compared(client, connect):
    v = connect(type_=1, mode="RTL")
    r = post(client, URL, {"items": [item(p1=5, p2=40, p3=300)]})
    assert r.status_code == 200
    v.store = lambda mt, items: [changed(m, param1=0, param3=min(m.param3, 255)) for m in items]
    assert post(client, URL, {"items": [item(p1=5, p2=40, p3=300)]}).json()["verified"] is True
    v.store = lambda mt, items: [changed(m, param2=0) for m in items]
    assert post(client, URL, {"items": [item(p2=40)]}).json()["verified"] is False


def test_known_mission(client, connect):
    v = connect()
    get = lambda: client.get(URL + "/known", headers=H).json()                                   # noqa: E731
    assert get() == {"total": None, "commands": None}
    v.reply("mission_current", 0, 2, 2, 0)
    post(client, URL, {"items": [item(22, 0, 0, 10), item()]})
    assert get() == {"total": 2, "commands": [22, 16]}
    v.reply("mission_current", 0, 5, 2, 0)                    # somebody else has written another one
    assert get() == {"total": 5, "commands": None}


# ---- read-back
READBACK = {"lat": lambda m: changed(m, x=m.x + 100), "lon": lambda m: changed(m, y=m.y - 100), "alt": lambda m: changed(m, z=m.z + 1),
            "command": lambda m: changed(m, command=17)}


@pytest.mark.parametrize("what", READBACK)
def test_mission_stored_differently_is_not_verified(client, connect, what):
    v = connect()
    v.store = lambda mt, items: [items[0], READBACK[what](items[1]), *items[2:]]
    r = post(client, URL, {"items": [item(), item()]})
    assert r.status_code == 200 and r.json()["verified"] is False


@pytest.mark.parametrize("store", [lambda i: i[:-1], lambda i: i + [i[-1]], lambda i: i[:1], lambda i: []], ids=["one lost", "one more", "home only", "nothing"])
def test_mission_of_another_length_is_not_verified(client, connect, store):
    v = connect()
    v.store = lambda mt, items: store(items)
    assert post(client, URL, {"items": [item(), item()]}).json()["verified"] is False


def test_small_rounding_is_accepted(client, connect):
    v = connect()
    v.store = lambda mt, items: [items[0], changed(items[1], x=items[1].x + 1, z=items[1].z + 0.01)]
    assert post(client, URL, {"items": [item()]}).json()["verified"] is True


@pytest.mark.parametrize("it,wrong", [(item(frame=3), {"frame": 0}), (item(177, 0, 0, 0, p1=1, p2=3), {"param1": 5.0}), (item(178, 0, 0, 0, p1=1, p2=5), {"param2": 25.0})])
def test_read_back_compares_everything(client, connect, it, wrong):
    v = connect()
    v.store = lambda mt, items: [items[0], items[1], changed(items[2], **wrong)]
    assert post(client, URL, {"items": [item(), it]}).json()["verified"] is False


def test_read_back_impossible(client, connect):
    v = connect()
    v.silent.add("MISSION_REQUEST_LIST")
    r = post(client, URL, {"items": [item()]})
    assert r.status_code == 200 and r.json()["result"] == 1 and r.json()["verified"] is False


# ---- the vehicle refuses, or stops answering
@pytest.mark.parametrize("result,name", [(1, "ERROR"), (4, "NO_SPACE"), (5, "INVALID"), (14, "DENIED")])
@pytest.mark.parametrize("path,items", [(URL, [item()]), (FENCE, [item(5003, *HOME, p1=100)]), (RALLY, [item(5100)])])
def test_upload_refused_by_the_vehicle(client, connect, path, items, result, name):
    v = connect()
    v.mission_result = result
    r = post(client, path, {"items": items})
    assert r.status_code == 409 and name in r.json()["detail"]


@pytest.mark.parametrize("silent", ["MISSION_COUNT", "MISSION_ITEM_INT"])
def test_upload_to_a_silent_vehicle(client, connect, monkeypatch, silent):
    v = connect()
    v.silent.add(silent)
    start = v.clock.now
    monkeypatch.setattr(VEHICLE, "last_heartbeat", start + 1e6)        # the heartbeat stays fresh, only the transfer hangs
    r = post(client, URL, {"items": [item()]})
    assert r.status_code == 409 and v.clock.now - start < 60
    assert FLIGHT.last_mission is None


def test_upload_can_be_repeated_after_a_failure(client, connect):
    v = connect()
    v.mission_result = 1
    assert post(client, URL, {"items": [item()]}).status_code == 409
    v.mission_result = 0
    assert post(client, URL, {"items": [item()]}).json()["verified"] is True


# ---- what the checks let through but the upload cannot send
UNSENDABLE = {"no position": {"command": 20}, "no command": {"lat": 40.001, "lon": 30.001, "alt": 20}, "parameter null": item(p1=None),
              "command 99999": item(99999), "command as text": item("16"), "position as text": item(lat="40.001"), "huge": item(20, alt=1e39)}


@pytest.mark.parametrize("bad", UNSENDABLE)
def test_an_accepted_mission_is_never_sent_half(client, connect, bad):
    v = connect()
    r = post(client, URL, {"items": [item(), UNSENDABLE[bad]], "confirm": True})
    assert (r.status_code == 200 and r.json()["verified"]) or (r.status_code == 422 and v.sent == [])


@pytest.mark.parametrize("text", ['{"command": 16, "lat": 40.001, "lon": 30.001, "alt": 20, "p1": "abc"}', '{"command": 20, "p2": [1]}', '{"command": Infinity}',
                                  '{"command": 16, "lat": 40.001, "lon": 30.001, "frame": Infinity}'])
def test_mission_parameter_of_a_wrong_type(client, connect, text):
    connect()
    assert raw(client, URL, f'{{"items": [{text}]}}').status_code == 422


@pytest.mark.parametrize("frame,alt", [(5, 9500), (6, 950), (6, -50), (11, -50), (2, 950), (99, 950)])
def test_unknown_altitude_reference(client, connect, frame, alt):
    v = connect()
    r = post(client, URL, {"items": [item(alt=alt, frame=frame)]})
    assert r.status_code in (409, 422) and v.sent == []


def test_no_mission_upload_while_parameters_load(client, connect):
    v = connect()
    VEHICLE.params_loading = True
    assert post(client, URL, {"items": [item(alt=400)]}).status_code == 409 and v.sent == []


# ------------------------------------------------------------------ download and deletion
def test_download(client, connect):
    v = connect()
    post(client, URL, {"items": [item(22, 0, 0, 10), item(alt=33, p1=4)]})
    v.sent.clear()
    r = client.get(URL, headers=H).json()
    assert r["ok"] and [(i["seq"], i["command"], i["alt"], i["p1"]) for i in r["result"]["items"]] == [(1, 22, 10, 0), (2, 16, 33, 4)]
    assert r["result"]["items"][1]["lat"] == 40.001 and r["result"]["home"]["lat"] == HOME[0]
    assert v.sent[-1].get_type() == "MISSION_ACK" and FLIGHT.last_mission == r["result"]
    assert not v.got("MISSION_COUNT", "MISSION_ITEM_INT", "MISSION_CLEAR_ALL")


def test_download_of_an_empty_vehicle(client, connect):
    connect()
    assert client.get(URL, headers=H).json()["result"] == {"home": None, "items": []}


@pytest.mark.parametrize("path", [URL, FENCE, RALLY])
@pytest.mark.parametrize("silent", ["MISSION_REQUEST_LIST", "MISSION_REQUEST_INT"])
def test_download_that_breaks_off(client, connect, path, silent):
    v = connect()
    post(client, URL, {"items": [item()]}); post(client, FENCE, {"items": [{"command": 5003, "lat": 40, "lon": 30, "p1": 100}]})
    post(client, RALLY, {"items": [item(5100)]})
    known = FLIGHT.last_mission
    start = v.clock.now
    v.clock.monotonic = lambda: start
    v.silent.add(silent)
    assert client.get(path, headers=H).status_code == 409 and FLIGHT.last_mission is known


def test_deletion(client, connect):
    v = connect()
    post(client, URL, {"items": [item()]})
    v.sent.clear()
    assert client.delete(URL, headers=H).status_code == 200
    assert [(m.get_type(), m.mission_type, m.target_system) for m in v.sent] == [("MISSION_CLEAR_ALL", 0, 1)] and v.missions[0] == []


def test_deleted_mission_disappears_for_observers(client, connect):
    connect()
    post(client, URL, {"items": [item()]})
    client.delete(URL, headers=H)
    assert not (FLIGHT.last_mission or {}).get("items")


def test_deletion_not_confirmed(client, connect):
    v = connect()
    v.silent.add("MISSION_CLEAR_ALL")
    assert client.delete(URL, headers=H).status_code == 409


@pytest.mark.parametrize("path", [URL, FENCE])
def test_deletion_refused_by_the_vehicle(client, connect, path):
    v = connect()
    v.silent.add("MISSION_CLEAR_ALL")
    v.on_message = lambda m: m.get_type() == "MISSION_CLEAR_ALL" and v.reply("mission_ack", 254, SOURCE_COMPONENT, M.MAV_MISSION_DENIED, m.mission_type)
    r = client.delete(path, headers=H) if path == URL else post(client, path, {"items": []})
    assert r.status_code == 409


# ------------------------------------------------------------------ geofence
def ring(cmd=5001, d=0.01, at=HOME, n=4):
    pts = [(d, d), (d, -d), (-d, -d), (-d, d)][:n]
    return [{"command": cmd, "lat": at[0] + a, "lon": at[1] + b, "p1": len(pts)} for a, b in pts]


CIRCLE = {"command": 5003, "lat": 40.0, "lon": 30.0, "p1": 250.0}


def test_fence_reaches_the_vehicle_exactly(client, connect):
    v = connect()
    items = ring() + [{**CIRCLE, "command": 5004, "lat": 40.005, "p1": 50.5}, {"command": 5000, "lat": 40.0, "lon": 30.0}]
    r = post(client, FENCE, {"items": items})
    assert r.json() == {"ok": True, "result": 6, "verified": True, "warnings": []}
    got = v.got("MISSION_ITEM_INT")
    assert [(m.seq, m.mission_type, m.frame, m.command, m.param1) for m in got] == [
        (0, 1, 0, 5001, 4), (1, 1, 0, 5001, 4), (2, 1, 0, 5001, 4), (3, 1, 0, 5001, 4), (4, 1, 0, 5004, 50.5), (5, 1, 0, 5000, 0)]
    assert (got[1].x, got[1].y) == (400100000, 299900000) and v.missions[0] == v.missions[2] == []


BAD_FENCES = {"two corners": ring(n=2), "corner missing": ring()[:3], "mixed": ring()[:2] + ring(5002)[2:], "radius 0": [{**CIRCLE, "p1": 0}],
              "radius 0.9": [{**CIRCLE, "p1": 0.9}], "radius 100001": [{**CIRCLE, "p1": 100001}], "negative radius": [{**CIRCLE, "p1": -5}],
              "waypoint": [{**CIRCLE, "command": 16}], "rally": [{**CIRCLE, "command": 5100}], "0,0": [{**CIRCLE, "lat": 0, "lon": 0}],
              "lat 91": [{**CIRCLE, "lat": 91}], "lon 181": [{**CIRCLE, "lon": 181}], "two returns": [{**CIRCLE, "command": 5000}] * 2,
              "201 items": [{**CIRCLE, "command": 5004}] * 201}


@pytest.mark.parametrize("bad", BAD_FENCES)
@pytest.mark.parametrize("confirm", [False, True])
def test_fence_refused(client, connect, bad, confirm):
    v = connect()
    assert refusal(post(client, FENCE, {"items": BAD_FENCES[bad], "confirm": confirm}), 422) and v.sent == []


@pytest.mark.parametrize("path", [FENCE, RALLY])
@pytest.mark.parametrize("body", [{}, {"items": None}, {"items": [{}]}, {"items": [{"command": "5003", "lat": 40, "lon": 30}]}, {"items": [{"command": 5003.0, "lat": 40, "lon": 30}]},
                                  {"items": [{"command": 5003, "lat": "40", "lon": 30}]}, {"items": [{"command": 5003, "lat": 40}]}, {"items": [CIRCLE] * 501},
                                  {"items": [CIRCLE], "confirm": "yes"}])
def test_fence_and_rally_with_wrong_types(client, connect, path, body):
    v = connect()
    assert post(client, path, body).status_code == 422 and v.sent == []


@pytest.mark.parametrize("items", [ring(at=(41.0, 30.0)), [{**CIRCLE, "lat": 40.01}]], ids=["polygon", "circle"])
def test_fence_that_does_not_contain_home(client, connect, items):
    v = connect()
    r = post(client, FENCE, {"items": items})
    assert need_confirm(r) and "OUTSIDE" in r.text and v.sent == []
    r = post(client, FENCE, {"items": items, "confirm": True})
    assert r.status_code == 200 and len(r.json()["warnings"]) == 1 and len(v.missions[1]) == len(items)


@pytest.mark.parametrize("path,items", [(FENCE, [CIRCLE]), (RALLY, [item(5100)]), (FENCE, []), (RALLY, [])], ids=str)
def test_change_in_flight_needs_confirmation(client, connect, path, items):
    v = connect(armed=True)
    r = post(client, path, {"items": items})
    assert need_confirm(r) and ("Geofence" if path == FENCE else "Rally") in r.text and v.sent == []
    assert post(client, path, {"items": items, "confirm": True}).status_code == 200 and v.sent


def test_confirmation_in_flight_mentions_the_warnings(client, connect):
    connect(armed=True)
    assert "OUTSIDE" in post(client, FENCE, {"items": ring(at=(41.0, 30.0))}).json()["detail"]["msg"]


@pytest.mark.parametrize("path,mt", [(FENCE, 1), (RALLY, 2)])
def test_empty_list_deletes(client, connect, path, mt):
    v = connect()
    post(client, URL, {"items": [item()]})
    v.sent.clear()
    r = post(client, path, {"items": []})
    assert r.json() == {"ok": True, "result": 0, "verified": True, "warnings": []}
    assert [(m.get_type(), m.mission_type) for m in v.sent] == [("MISSION_CLEAR_ALL", mt)] and len(v.missions[0]) == 2


@pytest.mark.parametrize("path,items,what", [(FENCE, [CIRCLE], {"param1": 100.0}), (FENCE, [CIRCLE], {"command": 5004}), (FENCE, [CIRCLE], {"x": 400001000}),
                                             (RALLY, [item(5100)], {"y": 300020000})])
def test_fence_stored_differently_is_not_verified(client, connect, path, items, what):
    v = connect()
    v.store = lambda mt, got: [changed(got[0], **what)]
    r = post(client, path, {"items": items})
    assert r.status_code == 200 and r.json()["verified"] is False


def test_rally_altitude_is_verified(client, connect):
    v = connect()
    v.store = lambda mt, got: [changed(got[0], z=5.0)]
    assert post(client, RALLY, {"items": [item(5100, alt=80)]}).json()["verified"] is False


def test_fence_read_back_impossible(client, connect):
    v = connect()
    v.silent.add("MISSION_REQUEST_LIST")
    r = post(client, FENCE, {"items": [CIRCLE]})
    assert r.status_code == 200 and r.json()["verified"] is False


# ArduPilot (AC_Fence::update) reads FENCE_TYPE only when FENCE_ENABLE changes: a type added to a fence that is on was never watched
FENCED = {**PARAMS, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 1.0, "FENCE_RADIUS": 300.0}
PARAM = "/api/vehicle/param"


def watch(v):
    return [(m.param1, m.param2) for m in v.commands(M.MAV_CMD_DO_FENCE_ENABLE)]


@pytest.mark.parametrize("types,asked", [(3, 3), (7, 7), (15, 7), (4, 4), (9, 1)])
def test_a_fence_type_added_later_is_watched(client, connect, types, asked):
    v = connect(params=FENCED)
    r = post(client, PARAM, {"name": "FENCE_TYPE", "value": types})
    assert r.json() == {"name": "FENCE_TYPE", "value": types}
    assert watch(v) == [(1, asked)]                      # never the lowest altitude: on the ground it would be a breach
    names = [m.param_id for m in v.got("PARAM_SET")]
    assert names == ["FENCE_TYPE"]                       # and the fence is not switched off for it


@pytest.mark.parametrize("params,name,value", [({**FENCED, "FENCE_ENABLE": 0.0}, "FENCE_TYPE", 3), (FENCED, "FENCE_TYPE", 8), (FENCED, "FENCE_TYPE", 0),
                                               (FENCED, "FENCE_RADIUS", 60), (FENCED, "WPNAV_SPEED", 600)])
def test_nothing_is_switched_on_that_was_not_asked_for(client, connect, params, name, value):
    v = connect(params=params)
    assert post(client, PARAM, {"name": name, "value": value}).json() == {"name": name, "value": value}
    assert watch(v) == []


@pytest.mark.parametrize("answer", [M.MAV_RESULT_FAILED, M.MAV_RESULT_UNSUPPORTED, None])
def test_a_type_the_vehicle_does_not_watch_is_not_reported_as_done(client, connect, answer):
    v = connect(params=FENCED)
    v.results[M.MAV_CMD_DO_FENCE_ENABLE] = answer
    r = post(client, PARAM, {"name": "FENCE_TYPE", "value": 4}).json()
    assert r["value"] == 4 and "does NOT watch" in r["warning"]


def test_shapes_written_to_a_fence_that_is_on_are_watched(client, connect):
    v = connect(params={**FENCED, "FENCE_TYPE": 7.0})
    assert post(client, FENCE, {"items": ring()}).json()["warnings"] == [] and watch(v) == [(1, 7)]


def test_shapes_the_vehicle_loads_a_moment_later_are_watched(client, connect):
    v = connect(params={**FENCED, "FENCE_TYPE": 4.0})
    v.results[M.MAV_CMD_DO_FENCE_ENABLE] = M.MAV_RESULT_FAILED

    def loaded(m):
        if m.get_type() == "COMMAND_LONG" and len(watch(v)) == 3:
            del v.results[M.MAV_CMD_DO_FENCE_ENABLE]
    v.on_message = loaded
    assert post(client, FENCE, {"items": ring()}).json()["warnings"] == [] and watch(v) == [(1, 4)] * 3


@pytest.mark.parametrize("params,items,text", [(FENCED, ring(), "does NOT watch these shapes"), ({**FENCED, "FENCE_ENABLE": 0.0}, ring(), None), ({**FENCED, "FENCE_TYPE": 7.0}, [], None)])
def test_shapes_that_nobody_watches_are_mentioned(client, connect, params, items, text):
    v = connect(params=params)
    warnings = post(client, FENCE, {"items": items}).json()["warnings"]
    assert watch(v) == [] and (text in warnings[0] if text else warnings == [])


@pytest.mark.parametrize("p1", ["NaN", "Infinity"])
@pytest.mark.parametrize("cmd", [5001, 5002])
def test_fence_corner_count_not_finite(client, connect, cmd, p1):
    connect()
    assert raw(client, FENCE, f'{{"items": [{{"command": {cmd}, "lat": 40, "lon": 30, "p1": {p1}}}]}}').status_code == 422


@pytest.mark.parametrize("p1", ["NaN", "Infinity"])
def test_fence_radius_not_finite(client, connect, p1):
    v = connect()
    assert refusal(raw(client, FENCE, f'{{"items": [{{"command": 5003, "lat": 40, "lon": 30, "p1": {p1}}}], "confirm": true}}'), 422) and v.sent == []


def test_fence_download(client, connect):
    v = connect()
    post(client, FENCE, {"items": [CIRCLE]})
    v.sent.clear()
    r = client.get(FENCE, headers=H).json()["result"]["items"]
    assert [(i["command"], i["lat"], i["lon"], i["p1"]) for i in r] == [(5003, 40.0, 30.0, 250.0)] and {m.mission_type for m in v.sent} == {1}


# ------------------------------------------------------------------ rally points
def rally(north=0, alt=20.0, **kw):
    return {"command": 5100, "lat": 40 + north * M_LAT, "lon": 30.0, "alt": alt, "p1": 0, **kw}


@pytest.mark.parametrize("frame", [0, 3, 10])
def test_a_rally_point_keeps_its_altitude_reference(client, connect, frame):
    """110 m above sea level was read as 110 m above home and written back like that; the page said "verified"."""
    v = connect()
    point = rally(alt=938 + 60 if frame == 0 else 60, frame=frame)
    r = post(client, RALLY, {"items": [point]})
    assert r.status_code == 200 and r.json()["verified"] is True and v.missions[2][0].frame == frame
    back = client.get(RALLY, headers=H).json()["result"]["items"][0]
    assert (back["frame"], back["alt"]) == (frame, point["alt"])
    v.store = lambda mt, items: [changed(m, frame=0 if frame else 3) for m in items]
    assert post(client, RALLY, {"items": [point]}).json()["verified"] is False


def test_rally_altitude_above_sea_level_is_checked_against_home(client, connect):
    connect()
    for alt, code in ((938, 422), (939, 200), (938 + 500, 200), (938 + 501, 422), (110, 422)):
        assert post(client, RALLY, {"items": [rally(alt=alt, frame=0)]}).status_code == code, alt


def test_rally_altitude_above_sea_level_without_home(client, connect):
    connect(home=None)
    r = post(client, RALLY, {"items": [rally(alt=998, frame=0)], "confirm": True})
    assert refusal(r, 422) and "home is not known" in r.text


INSIDE = {"FENCE_ENABLE": 1.0, "FENCE_TYPE": 7.0, "FENCE_ALT_MAX": 40.0, "FENCE_RADIUS": 80.0}


@pytest.mark.parametrize("params,north,alt,ask", [
    (INSIDE, 79, 39, False), (INSIDE, 79, 41, True), (INSIDE, 81, 39, True), ({**INSIDE, "FENCE_ENABLE": 0.0}, 81, 41, False),
    ({**INSIDE, "FENCE_ENABLE": 0.0, "FENCE_AUTOENABLE": 3.0}, 81, 39, True), ({**INSIDE, "FENCE_TYPE": 4.0}, 81, 41, False)])
def test_a_rally_point_that_a_copter_ignores(client, connect, params, north, alt, ask):
    """AP_Rally_Copter::is_valid: the copter landed at home, and the page had said "written and verified"."""
    v = connect(params={**PARAMS, **params})
    r = post(client, RALLY, {"items": [rally(north, alt)]})
    assert need_confirm(r) and "will not use it" in r.text and v.sent == [] if ask else r.status_code == 200
    if ask:
        r = post(client, RALLY, {"items": [rally(north, alt)], "confirm": True})
        assert r.status_code == 200 and len(r.json()["warnings"]) == 1


def test_a_plane_uses_every_rally_point(client, connect):
    connect(params={**PARAMS, **INSIDE}, type_=1, mode="RTL")
    assert post(client, RALLY, {"items": [rally(200, 60)]}).status_code == 200


@pytest.mark.parametrize("how", ["written", "read"])
@pytest.mark.parametrize("command,ask", [(5001, (False, True)), (5002, (True, False)), (5003, (False, True)), (5004, (True, False))])
def test_a_rally_point_and_the_shapes_of_the_fence(client, connect, command, ask, how):
    """A shape around home of about 50 m: is the point inside or outside refused?"""
    connect(params={**PARAMS, "FENCE_ENABLE": 1.0, "FENCE_TYPE": 4.0})
    shape = [{**p, "command": command} for p in ring(at=HOME)] if command < 5003 else [{"command": command, "lat": HOME[0], "lon": HOME[1], "p1": 50}]
    assert post(client, FENCE, {"items": shape, "confirm": True}).status_code == 200
    if how == "read":
        FLIGHT.fence = []
        assert client.get(FENCE, headers=H).status_code == 200
    for north, expected in zip((5, 5000 - 1), ask):
        r = post(client, RALLY, {"items": [rally(north)]})
        assert need_confirm(r) and "will not use it" in r.text if expected else r.status_code == 200, north


def test_rally_reaches_the_vehicle_exactly(client, connect):
    v = connect()
    assert post(client, RALLY, {"items": [item(5100, 40.001, 30.002, 45), item(5100, -40.001, 30.002, 1)], "confirm": True}).json()["verified"] is True
    assert uploaded(v, 2) == [(0, 3, 5100, 400010000, 300020000, 45), (1, 3, 5100, -400010000, 300020000, 1)]      # 3 = relative to home
    r = client.get(RALLY, headers=H).json()["result"]["items"]
    assert [i["alt"] for i in r] == [45, 1]


@pytest.mark.parametrize("bad", [item(5100, alt=0), item(5100, alt=-1), item(5100, alt=501), item(16), item(5003), item(5100, 91), item(5100, 40, 181), item(5100, 0, 0)],
                         ids=str)
def test_rally_refused(client, connect, bad):
    v = connect()
    assert refusal(post(client, RALLY, {"items": [item(5100), bad], "confirm": True}), 422) and v.sent == []


@pytest.mark.parametrize("count,code", [(50, 200), (51, 422)])
def test_number_of_rally_points(client, connect, count, code):
    connect()
    assert post(client, RALLY, {"items": [item(5100)] * count}).status_code == code


@pytest.mark.parametrize("metres,ask", [(4999, False), (5001, True)])
def test_rally_point_far_away(client, connect, metres, ask):
    v = connect()
    body = {"items": [item(5100, 40 + metres * M_LAT, 30)]}
    r = post(client, RALLY, body)
    assert need_confirm(r) and v.sent == [] if ask else r.status_code == 200
    assert post(client, RALLY, {**body, "confirm": True}).status_code == 200
