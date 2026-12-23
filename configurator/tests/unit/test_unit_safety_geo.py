"""Validation of missions, geofences and rally points, and the geometry behind it."""
import math
import random

import pytest
from pymavlink import mavutil

from app import safety
from app.flight import MISSION_COMMANDS
from app.safety import SafetyError

NAN, INF = math.nan, math.inf
R = 6371000.0
M_PER_DEG = math.pi * R / 180
HOME = {"lat": 40.0, "lon": 30.0, "alt": 100.0}
NOPOS = {k for k, (_n, _p, pos) in MISSION_COMMANDS.items() if not pos}         # what the server passes
WITH_POS = sorted(set(MISSION_COMMANDS) - NOPOS)
BAD_COORD = [(90.0001, 30), (-90.0001, 30), (40, 180.0001), (40, -180.0001), (400000000, 300000000)]


def refused(fn, *a, **kw) -> SafetyError:
    with pytest.raises(SafetyError) as e:
        fn(*a, **kw)
    assert str(e.value).strip()
    return e.value


def wp(**kw):
    return {"command": 16, "frame": 3, "lat": 40.0, "lon": 30.0, "alt": 20.0, **kw}


def mission(*items, home=HOME, **kw):
    return safety.check_mission(list(items), home, nav_without_pos=NOPOS, **kw)


# ------------------------------------------------------------------ distance
@pytest.mark.parametrize("a,b,metres", [
    ((0, 0), (0, 0), 0), ((0, 0), (1, 0), M_PER_DEG), ((0, 0), (0, 1), M_PER_DEG), ((60, 10), (60, 11), 55596.93),
    ((0, 179.9), (0, -179.9), 0.2 * M_PER_DEG), ((-45, -180), (-45, 180), 0), ((90, 0), (90, 137), 0), ((-90, -20), (-90, 90), 0),
    ((89.9, 0), (89.9, 180), 0.2 * M_PER_DEG), ((90, 0), (-90, 0), math.pi * R), ((0, 0), (0, 180), math.pi * R), ((0, 0), (90, 77), math.pi * R / 2)])
def test_known_distances(a, b, metres):
    assert safety.distance_m(*a, *b) == pytest.approx(metres, abs=0.05, rel=1e-6)
    assert safety.distance_m(*b, *a) == pytest.approx(safety.distance_m(*a, *b), abs=1e-6)


def test_distance_agrees_with_the_chord_formula():
    """Independent calculation: angle between the two position vectors."""
    rnd = random.Random(7)
    for _i in range(500):
        p = [(rnd.uniform(-90, 90), rnd.uniform(-180, 180)) for _k in range(2)]
        u, v = [(math.cos(math.radians(la)) * math.cos(math.radians(lo)), math.cos(math.radians(la)) * math.sin(math.radians(lo)),
                 math.sin(math.radians(la))) for la, lo in p]
        assert safety.distance_m(*p[0], *p[1]) == pytest.approx(2 * R * math.asin(min(1, math.dist(u, v) / 2)), abs=0.5)


def test_distance_resolves_centimetres():
    assert safety.distance_m(40, 30, 40 + 0.01 / M_PER_DEG, 30) == pytest.approx(0.01, rel=1e-3)


# ------------------------------------------------------------------ point in polygon
SQUARE = [(39.0, 29.0), (39.0, 32.0), (41.0, 32.0), (41.0, 29.0)]                    # 2 degrees high, 3 wide
CONCAVE = [(0, 0), (0, 10), (10, 10), (10, 6), (4, 6), (4, 4), (10, 4), (10, 0)]     # U, open towards north


@pytest.mark.parametrize("p,inside", [((40, 30), True), ((39.001, 29.001), True), ((40.999, 31.999), True), ((38.999, 30), False),
                                      ((41.001, 30), False), ((40, 28.999), False), ((40, 32.001), False), ((30, 40), False), ((-40, -30), False)])
def test_square(p, inside):
    for poly in (SQUARE, SQUARE[::-1], SQUARE[2:] + SQUARE[:2]):         # direction and start corner do not matter
        assert safety.point_in_polygon(*p, poly) is inside


@pytest.mark.parametrize("p,inside", [((2, 5), True), ((8, 2), True), ((8, 8), True), ((8, 5), False), ((11, 5), False), ((5, -1), False)])
def test_concave_polygon(p, inside):
    assert safety.point_in_polygon(*p, CONCAVE) is inside


def test_polygon_around_the_null_island_and_the_equator():
    assert safety.point_in_polygon(0, 0, [(-1, -1), (-1, 1), (1, 1), (1, -1)])


def test_degenerate_polygons_contain_nothing():
    for poly in ([], [(40, 30)], [(39, 29), (41, 31)], [(40, 30)] * 4):
        assert not safety.point_in_polygon(40, 30, poly)


def test_polygon_across_the_date_line():
    fiji = [(-18, 179), (-18, -179), (-16, -179), (-16, 179)]
    for poly in (fiji, fiji[1:] + fiji[:1], fiji[::-1]):
        for lon in (179.9, -179.9, 180, -180):
            assert safety.point_in_polygon(-17, lon, poly)
        for lon in (178.9, -178.9, 0, 90):
            assert not safety.point_in_polygon(-17, lon, poly)


# ------------------------------------------------------------------ mission: number of items
@pytest.mark.parametrize("confirm", [False, True])
def test_empty_mission_never_accepted(confirm):
    e = refused(mission, confirm=confirm)
    assert e.code == 422 and not e.need_confirm


def test_mission_item_limit():
    assert mission(*[wp()] * 700) == []
    assert refused(mission, *[wp()] * 701, confirm=True).code == 422


# ------------------------------------------------------------------ mission: fields
@pytest.mark.parametrize("field", ["command", "lat", "lon", "alt", "frame"])
@pytest.mark.parametrize("bad", [None, "", "abc", "40,5", [40], {}, "1e"])
def test_non_numeric_field_names_the_item(field, bad):
    e = refused(mission, wp(), wp(**{field: bad}), confirm=True)
    assert e.code == 422 and "Item 2" in str(e)


@pytest.mark.parametrize("cmd", [16, 22, 20, 177])                     # also commands whose position is not used
@pytest.mark.parametrize("field", ["lat", "lon", "alt"])
@pytest.mark.parametrize("bad", [NAN, INF, -INF, "nan", "inf"])
def test_nonfinite_coordinates_refused(cmd, field, bad):
    e = refused(mission, wp(command=cmd, **{field: bad}), confirm=True)
    assert e.code == 422 and not e.need_confirm


@pytest.mark.parametrize("cmd", [16, 177, 178])
@pytest.mark.parametrize("field", ["p1", "p2", "p3", "p4"])
@pytest.mark.parametrize("bad", [NAN, INF, -INF, "nan"])
def test_nonfinite_parameters_refused(cmd, field, bad):
    e = refused(mission, wp(command=cmd, **{field: bad}), confirm=True)
    assert e.code == 422 and field in str(e)


@pytest.mark.parametrize("value", [0, 5, -1, 0.5, -2.5e6])
def test_usable_parameters_accepted(value):
    assert mission(wp(p1=value, p2=value, p3=value, p4=value)) == []


@pytest.mark.parametrize("bad", ["abc", "7", "", None, True, [1], {"a": 1}, 1e39, 10**400])
def test_text_in_parameters_refused(bad):
    assert refused(mission, wp(p1=bad)).code == 422


@pytest.mark.parametrize("field", ["command", "frame"])
def test_infinite_command_or_frame_refused(field):
    assert refused(mission, wp(**{field: INF})).code == 422


@pytest.mark.parametrize("item", [dict(lat=True, lon=True), dict(lat=True), dict(lon=False)])
def test_booleans_are_not_coordinates(item):
    assert refused(mission, wp(**item), home=None, confirm=True).code == 422


@pytest.mark.parametrize("cmd", WITH_POS)
@pytest.mark.parametrize("lat,lon", BAD_COORD)
def test_coordinate_out_of_range_for_every_command_with_a_position(cmd, lat, lon):
    e = refused(mission, wp(), wp(command=cmd, lat=lat, lon=lon), confirm=True)
    assert e.code == 422 and "Item 2" in str(e)


@pytest.mark.parametrize("lat,lon", [(90, 180), (-90, -180), (0, 30), (40, 0), (2e-7, 0), (0, 2e-7)])
def test_valid_extreme_coordinates(lat, lon):
    assert mission(wp(lat=lat, lon=lon), home=None) == []


@pytest.mark.parametrize("cmd", [16, 82, 179, 201, 195, 36])
@pytest.mark.parametrize("lat,lon", [(0, 0), (-0.0, 0.0), (9e-8, -9e-8)])
def test_position_not_entered(cmd, lat, lon):
    e = refused(mission, wp(command=cmd, lat=lat, lon=lon), home=None, confirm=True)
    assert e.code == 422 and "0,0" in str(e)


@pytest.mark.parametrize("cmd", [-1, 65536, 16.5, True, "16"])
def test_command_number_must_fit_the_message(cmd):
    assert refused(mission, wp(command=cmd), confirm=True).code == 422


@pytest.mark.parametrize("target,ok", [(1, True), (3, True), (2.0, True), (0, False), (4, False), (-1, False), (1.5, False), (1e9, False)])
def test_jump_target_is_an_item_of_the_mission(target, ok):
    items = [wp(), {"command": 177, "p1": target, "p2": -1}, wp()]
    if ok:
        assert mission(*items) == []
    else:
        e = refused(mission, *items, confirm=True)
        assert e.code == 422 and "Item 2" in str(e) and "1..3" in str(e)


@pytest.mark.parametrize("frame", [1, 2, 4, 7, 12, 99, -1])
def test_unknown_altitude_reference(frame):
    e = refused(mission, wp(frame=frame), confirm=True)
    assert e.code == 422 and str(frame) in str(e)
    assert mission({"command": 178, "frame": frame}) == []              # no position: the frame means nothing (QGC plans use 2)


def test_missing_coordinates_are_not_entered_coordinates():
    assert "0,0" in str(refused(mission, {"command": 16, "alt": 20}))
    assert "non-numeric" in str(refused(mission, {}))                  # no command: not guessed


@pytest.mark.parametrize("cmd", sorted(NOPOS))
def test_commands_without_a_position_need_none(cmd):
    assert mission({"command": cmd, "p1": 1}) == [] == mission({"command": cmd, "p1": 1, "lat": 0, "lon": 0, "alt": 0})


def test_position_table_agrees_with_mavlink():
    enum = mavutil.mavlink.enums["MAV_CMD"]
    assert {c for c in MISSION_COMMANDS if enum[c].has_location} == set(WITH_POS)


def test_builtin_table_agrees_with_mavlink():
    enum = mavutil.mavlink.enums["MAV_CMD"]
    assert [enum[c].name for c in sorted(safety.NAV_WITHOUT_POS) if enum[c].has_location] == []


def test_vertical_takeoff_without_a_position():
    assert mission(wp(command=22, lat=0, lon=0, alt=20)) == []
    assert refused(mission, wp(command=22, lat=0, lon=30.0), home=HOME).need_confirm       # half a position is a position


# ------------------------------------------------------------------ mission: altitude
@pytest.mark.parametrize("frame", [3, 6, 10, 11])
@pytest.mark.parametrize("limit,effective", [(None, 500), (0, 500), (120.0, 120), (800.0, 800)])
def test_altitude_limit_is_inclusive(frame, limit, effective):
    for ok in (0, 1, effective):
        assert mission(wp(alt=ok, frame=frame), alt_limit=limit) == []
    high = wp(alt=math.nextafter(effective, INF), frame=frame)
    e = refused(mission, wp(), high, alt_limit=limit)
    assert e.need_confirm and "Item 2" in str(e) and "confirm" in str(e)
    warn = mission(wp(), high, alt_limit=limit, confirm=True)
    assert len(warn) == 1 and "Item 2" in warn[0] and f"{effective:g}" in warn[0]


@pytest.mark.parametrize("frame", [3, 6, 10, 11])
@pytest.mark.parametrize("alt", [-0.01, -1, -1000])
def test_negative_relative_altitude_cannot_be_confirmed(frame, alt):
    e = refused(mission, wp(alt=alt, frame=frame), confirm=True)
    assert e.code == 422 and not e.need_confirm


def test_altitude_above_sea_level_may_be_negative():
    assert mission(wp(frame=0, alt=-20), home={**HOME, "alt": -430.0}) == []               # Dead Sea
    assert mission(wp(frame=0, alt=-20), home={**HOME, "alt": None}) == []


@pytest.mark.parametrize("alt,command,ask", [(99.9, 16, True), (100, 16, False), (50, 16, True), (0, 21, True), (50, 85, True), (100, 21, False)])
def test_altitude_above_sea_level_that_is_below_home(alt, command, ask):
    if ask:
        e = refused(mission, wp(frame=0, alt=alt, command=command))
        assert e.need_confirm and "BELOW home" in str(e)
    assert len(mission(wp(frame=0, alt=alt, command=command), confirm=True)) == ask          # 21: a plane lands at this height, even inside the ground


def test_long_list_of_questions_is_cut():
    text = str(refused(mission, *[wp(alt=600)] * 20))
    assert text.count("above the limit") == safety.MAX_QUESTIONS and "and 15 more" in text


@pytest.mark.parametrize("alt", [9000, -5])
def test_vertical_takeoff_altitude_is_checked(alt):
    refused(mission, wp(command=22, lat=0, lon=0, alt=alt))


def test_vertical_takeoff_height_can_be_confirmed():
    high = wp(command=22, lat=0, lon=0, alt=501)
    assert refused(mission, high).need_confirm and len(mission(high, confirm=True)) == 1


@pytest.mark.parametrize("frame", [6, 11, 99])
@pytest.mark.parametrize("alt", [-20, 9000])
def test_altitude_is_checked_in_every_frame_sent_as_relative(frame, alt):
    refused(mission, wp(frame=frame, alt=alt))


@pytest.mark.parametrize("frame", [0, 5])
def test_altitude_limit_above_sea_level(frame):
    assert mission(wp(frame=frame, alt=600)) == []                       # home is at 100 m: 500 m above it
    assert refused(mission, wp(frame=frame, alt=600.1)).need_confirm
    assert len(mission(wp(frame=frame, alt=600.1), confirm=True)) == 1
    for home in (None, {"lat": 40.0, "lon": 30.0}, {**HOME, "alt": None}):
        assert mission(wp(frame=frame, alt=600.1), home=home) == []      # nothing to compare with


@pytest.mark.parametrize("confirm", [False, True])
def test_terrain_altitude_without_terrain_data(confirm):
    e = refused(mission, wp(), wp(frame=10), terrain_ok=False, confirm=confirm)
    assert e.code == 422 and "Item 2" in str(e) and not e.need_confirm
    assert mission(wp(frame=10), terrain_ok=True) == []
    assert mission(wp(frame=3), wp(frame=0, alt=120), {"command": 20, "frame": 10}, terrain_ok=False) == []


# ------------------------------------------------------------------ mission: distance from home
@pytest.mark.parametrize("dlat,dlon", [(1, 0), (-1, 0), (0, 1), (0, -1)])
def test_distance_from_home_in_every_direction(monkeypatch, dlat, dlon):
    monkeypatch.setattr(safety, "MAX_WP_DIST_M", 5000.0)
    home = {"lat": 60.0, "lon": 30.0}

    def at(m):
        return wp(lat=60.0 + dlat * m / M_PER_DEG, lon=30.0 + dlon * m / (M_PER_DEG * 0.5))
    assert mission(at(4990), home=home) == []
    e = refused(mission, at(5010), home=home)
    assert e.need_confirm and "5.0 km" in str(e)
    assert len(mission(at(5010), at(100), at(6000), home=home, confirm=True)) == 2


def test_distance_limit_is_inclusive(monkeypatch):
    monkeypatch.setattr(safety, "distance_m", lambda *a: safety.MAX_WP_DIST_M)
    assert mission(wp()) == []
    monkeypatch.setattr(safety, "distance_m", lambda *a: math.nextafter(safety.MAX_WP_DIST_M, INF))
    assert refused(mission, wp()).need_confirm


@pytest.mark.parametrize("home", [None, {}, {"lat": None, "lon": None}])
def test_unknown_home_does_not_stop_the_other_checks(home):
    assert mission(wp(lat=-40), home=home) == []
    refused(mission, wp(lat=91), home=home)


def test_home_on_the_equator_counts():
    assert refused(mission, wp(), home={"lat": 0.0, "lon": 0.0}).need_confirm         # 0.0 is a latitude, not "unknown"


def test_confirmation_collects_every_warning_and_hides_no_error():
    far_high = wp(lat=41, alt=600)
    warn = mission(far_high, wp(), wp(alt=501), confirm=True)
    assert [w.split()[1].rstrip(":") for w in warn] == ["1", "1", "3"]
    refused(mission, far_high, wp(lat=NAN), confirm=True)


def test_checks_do_not_change_the_items():
    items = [wp(p1=1), {"command": 20}]
    copy = [dict(i) for i in items]
    safety.check_mission(items, HOME)
    assert items == copy


# ------------------------------------------------------------------ fence
def corner(cmd, lat, lon, n):
    return {"command": cmd, "lat": lat, "lon": lon, "p1": n}


def poly(cmd, pts, n=None):
    return [corner(cmd, a, b, len(pts) if n is None else n) for a, b in pts]


AWAY = [(a + 5, b) for a, b in SQUARE]
CIRCLE = {"command": 5003, "lat": 40.0, "lon": 30.0, "p1": 100}


def test_empty_fence_is_valid():
    assert safety.check_fence([], HOME) == [] == safety.check_rally([], HOME)


def test_fence_item_limit():
    out = {**CIRCLE, "command": 5004}
    assert safety.check_fence([out] * 200, None) == []
    assert refused(safety.check_fence, [out] * 201, HOME).code == 422


@pytest.mark.parametrize("cmd", [5001, 5002])
@pytest.mark.parametrize("n", [-3, 0, 1, 2, 2.9, None])
def test_polygon_needs_three_corners(cmd, n):
    assert refused(safety.check_fence, [corner(cmd, *p, n) for p in SQUARE], HOME).code == 422


@pytest.mark.parametrize("cmd", [5001, 5002])
def test_triangle_is_the_smallest_polygon(cmd):
    warn = safety.check_fence(poly(cmd, [(39, 29), (39, 32), (42, 30)]), HOME)
    assert warn == [] if cmd == 5001 else len(warn) == 1 and "INSIDE the forbidden zone" in warn[0]
    assert safety.check_fence(poly(5002, [(50, 29), (50, 32), (52, 30)]), HOME) == []


@pytest.mark.parametrize("change", [
    lambda i: i[:3], lambda i: i[:2] + [{**i[2], "command": 5002}] + i[3:], lambda i: i[:2] + [{**i[2], "p1": 3}] + i[3:],
    lambda i: i[:2] + [{**i[2], "p1": 0}] + i[3:], lambda i: i[:2] + [CIRCLE] + i[2:], lambda i: [{**c, "p1": 5} for c in i],
    lambda i: [{k: v for k, v in c.items() if k != "command" or n != 2} for n, c in enumerate(i)]])
def test_damaged_polygon_refused(change):
    assert refused(safety.check_fence, change(poly(5001, SQUARE)), HOME).code == 422


@pytest.mark.parametrize("k", range(4))
@pytest.mark.parametrize("lat,lon", [*BAD_COORD, (NAN, 30), (40, INF), (0, 0), (None, 30), ("x", 30), (40, None)])
def test_every_corner_is_checked(k, lat, lon):
    items = poly(5002, SQUARE)
    items[k].update(lat=lat, lon=lon)
    e = refused(safety.check_fence, items, HOME)
    assert e.code == 422 and str(k + 1) in str(e)


@pytest.mark.parametrize("cmd,pts,warnings", [(5001, SQUARE, 0), (5001, AWAY, 1), (5002, AWAY, 0)])
def test_home_against_polygons(cmd, pts, warnings):
    assert len(safety.check_fence(poly(cmd, pts), HOME)) == warnings
    assert safety.check_fence(poly(cmd, pts), None) == [] == safety.check_fence(poly(cmd, pts), {"lat": None, "lon": None})


def test_items_after_a_polygon_are_still_checked():
    items = poly(5002, AWAY) + poly(5001, AWAY) + [{**CIRCLE, "lat": 41.0}]
    warn = safety.check_fence(items, HOME)
    assert len(warn) == 2 and "Fence 5" in warn[0] and "Fence 9" in warn[1]
    e = refused(safety.check_fence, poly(5002, AWAY) + [{**CIRCLE, "p1": 0}], HOME)
    assert "Fence 5" in str(e)


@pytest.mark.parametrize("cmd", [5003, 5004])
@pytest.mark.parametrize("r,ok", [(1, True), (100_000, True), (0.999, False), (100_000.1, False), (0, False), (-50, False), (None, False),
                                  (NAN, False), (INF, False), (-INF, False)])
def test_circle_radius(cmd, r, ok):
    items = [{**CIRCLE, "command": cmd, "p1": r}]
    if ok:
        warn = safety.check_fence(items, HOME)
        assert warn == [] if cmd == 5003 else len(warn) == 1 and "INSIDE the forbidden zone" in warn[0]
    else:
        assert refused(safety.check_fence, items, HOME).code == 422


def test_circle_around_home(monkeypatch):
    c = {**CIRCLE, "lat": 40.0 + 100 / M_PER_DEG}
    assert safety.check_fence([{**c, "p1": 101}], HOME) == []
    warn = safety.check_fence([{**c, "p1": 99}], HOME)
    assert len(warn) == 1 and "OUTSIDE" in warn[0]
    assert safety.check_fence([{**c, "p1": 99, "command": 5004}], HOME) == []
    monkeypatch.setattr(safety, "distance_m", lambda *a: 99.0)                       # on the circle is not outside
    assert safety.check_fence([{**c, "p1": 99}], HOME) == []


def test_only_one_return_point():
    ret = {"command": 5000, "lat": 40.0, "lon": 30.0}
    assert safety.check_fence([ret, CIRCLE], HOME) == []
    assert "one return" in str(refused(safety.check_fence, [ret, CIRCLE, ret], HOME))


@pytest.mark.parametrize("cmd", [None, "x", [], 16, 0, -1, 4999, 5005, 5100, 65535])
def test_other_commands_are_no_fence(cmd):
    assert refused(safety.check_fence, [{**CIRCLE, "command": cmd}], HOME).code == 422


@pytest.mark.parametrize("n", [NAN, INF, 4.5, "4", True, [4]])
def test_nonfinite_corner_count_refused(n):
    assert refused(safety.check_fence, poly(5001, SQUARE, n), HOME).code == 422


# ------------------------------------------------------------------ rally
RALLY = {"command": 5100, "lat": 40.0, "lon": 30.0, "alt": 30}


def test_rally_item_limit():
    assert safety.check_rally([RALLY] * 50, HOME) == []
    assert refused(safety.check_rally, [RALLY] * 51, HOME).code == 422


@pytest.mark.parametrize("alt,ok", [(0.1, True), (500, True), (500.01, False), (0, False), (-1, False), (None, False), (NAN, False), (INF, False)])
def test_rally_altitude(alt, ok):
    if ok:
        assert safety.check_rally([{**RALLY, "alt": alt}], HOME) == []
    else:
        e = refused(safety.check_rally, [RALLY, {**RALLY, "alt": alt}], HOME)
        assert e.code == 422 and "Rally 2" in str(e)


@pytest.mark.parametrize("lat,lon", [*BAD_COORD, (NAN, 30), (0, 0), (None, 30)])
def test_rally_coordinates(lat, lon):
    assert refused(safety.check_rally, [{**RALLY, "lat": lat, "lon": lon}], HOME).code == 422


@pytest.mark.parametrize("cmd", [16, 5000, 5001, 5004, 5101, 0])
def test_other_commands_are_no_rally_point(cmd):
    assert refused(safety.check_rally, [{**RALLY, "command": cmd}], HOME).code == 422


def test_rally_distance(monkeypatch):
    monkeypatch.setattr(safety, "MAX_WP_DIST_M", 5000.0)
    near, far = ({**RALLY, "lat": 40.0 + m / M_PER_DEG} for m in (4990, 5010))
    assert safety.check_rally([near], HOME) == []
    warn = safety.check_rally([near, far], HOME)
    assert len(warn) == 1 and "Rally 2" in warn[0] and "5 km" in warn[0]
    assert safety.check_rally([far], None) == [] == safety.check_rally([far], {"lat": None})
