"""app/adsb.py: decoding, expiry, capacity, distances and alert levels.

Fields and flags: https://mavlink.io/en/messages/common.html#ADSB_VEHICLE . Every message really goes over the wire format.
"""
import json
import math
import threading
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st
from pymavlink.dialects.v20 import ardupilotmega as m

from app import adsb
from app.adsb import Traffic
from app.safety import distance_m as distance
from app.settings import SETTINGS

ALL = 1 | 2 | 4 | 8 | 16 | 32 | 128
M_PER_DEG = math.pi * 6371000 / 180                     # along a meridian


def packet(**d):
    v = {"ICAO_address": 1, "lat": 0, "lon": 0, "altitude_type": 0, "altitude": 0, "heading": 0, "hor_velocity": 0, "ver_velocity": 0,
         "callsign": b"", "emitter_type": 0, "tslc": 0, "flags": 3, "squawk": 0} | d
    raw = bytes(m.MAVLink_adsb_vehicle_message(**v).pack(m.MAVLink(None, 1, 1)))
    return m.MAVLink(None).parse_buffer(raw)[0]


@pytest.fixture
def tr():
    SETTINGS.force(adsb=True)
    t = Traffic()
    t.now = 1000.0
    t.clock = lambda: t.now
    return t


def own(lat=0.0, lon=0.0, alt=100.0):
    return {"lat": lat, "lon": lon, "alt_amsl": alt}


def one(tr, o=None, **d):
    tr.handle(packet(**d))
    return next(a for a in tr.state(o or own())["aircraft"] if a["icao"] == d.get("ICAO_address", 1))


def north(metres):
    return round(metres / M_PER_DEG * 1e7)


# ================================================================= distance
@pytest.mark.parametrize("a,b,want", [
    ((0, 0), (0, 0), 0), ((0, 0), (1, 0), 111195), ((0, 0), (0, 1), 111195), ((60, 0), (60, 1), 55597), ((-60, 0), (-60, 1), 55597),
    ((0, 179.5), (0, -179.5), 111195), ((0, -179.5), (0, 179.5), 111195), ((89.5, 0), (89.5, 180), 111195), ((90, 0), (90, 123), 0),
    ((-90, 0), (90, 0), math.pi * 6371000), ((0, 0), (0, 180), math.pi * 6371000), ((41.0, 29.0), (39.9, 32.8), 344_000)])
def test_distance(a, b, want):
    assert distance(*a, *b) == pytest.approx(want, rel=0.01, abs=1)
    assert distance(*b, *a) == pytest.approx(distance(*a, *b), abs=1e-3)


@settings(max_examples=100, deadline=None)
@given(st.floats(-90, 90), st.floats(-180, 180), st.floats(-90, 90), st.floats(-180, 180))
def test_distance_is_always_a_number_within_half_the_earth(a, b, c, d):
    assert 0 <= distance(a, b, c, d) <= math.pi * 6371000 + 1


# ================================================================= decoding
def test_units(tr):
    a = one(tr, lat=413456789, lon=-291234567, altitude=1234567, heading=27123, hor_velocity=12345, ver_velocity=-375, callsign=b"THY123",
            flags=ALL, squawk=7700, ICAO_address=0xABCDEF)
    assert (a["lat"], a["lon"]) == pytest.approx((41.3456789, -29.1234567), abs=1e-9)
    assert (a["alt"], a["heading"], a["speed"], a["climb"]) == pytest.approx((1234.567, 271.23, 123.45, -3.75))
    assert (a["callsign"], a["squawk"], a["icao"], a["simulated"]) == ("THY123", 7700, 0xABCDEF, False)
    assert "seen" not in a


@pytest.mark.parametrize("bit,field,value", [
    (m.ADSB_FLAGS_VALID_ALTITUDE, "alt", 50), (m.ADSB_FLAGS_VALID_HEADING, "heading", 90), (m.ADSB_FLAGS_VALID_VELOCITY, "speed", 12),
    (m.ADSB_FLAGS_VERTICAL_VELOCITY_VALID, "climb", 3), (m.ADSB_FLAGS_VALID_CALLSIGN, "callsign", "TC1"), (m.ADSB_FLAGS_VALID_SQUAWK, "squawk", 1200),
    (m.ADSB_FLAGS_VALID_COORDS, "lat", 1)])
def test_each_flag_controls_its_own_field(tr, bit, field, value):
    raw = dict(lat=10_000_000, lon=20_000_000, altitude=50_000, heading=9000, hor_velocity=1200, ver_velocity=300, callsign=b"TC1", squawk=1200)
    fields = {"lat", "lon", "alt", "heading", "speed", "climb", "callsign", "squawk"}
    a = one(tr, flags=bit, **raw)
    known = {field} | ({"lon"} if field == "lat" else set())
    assert a[field] == pytest.approx(value) if not isinstance(value, str) else a[field] == value
    assert {k for k in fields if a[k] is not None} == known
    b = one(tr, flags=(ALL | 64 | 256 | 32768) & ~bit, **raw)
    assert {k for k in fields if b[k] is None} == known


@pytest.mark.parametrize("field,wire,shown", [("altitude", "alt", 0), ("heading", "heading", 0), ("hor_velocity", "speed", 0),
                                              ("ver_velocity", "climb", 0), ("squawk", "squawk", 0)])
def test_valid_zero_is_zero_not_unknown(tr, field, wire, shown):
    a = one(tr, flags=ALL, **{field: 0})
    assert a[wire] == shown and a[wire] is not None and (a["lat"], a["lon"]) == (0, 0)


@pytest.mark.parametrize("mm,alt", [(-430_000, -430), (0, 0), (1, 0.001), (2 ** 31 - 1, 2147483.647), (-(2 ** 31), -2147483.648)])
@pytest.mark.parametrize("kind", [m.ADSB_ALTITUDE_TYPE_PRESSURE_QNH, m.ADSB_ALTITUDE_TYPE_GEOMETRIC])
def test_altitude_is_millimetres_for_both_types(tr, kind, mm, alt):
    assert one(tr, altitude=mm, altitude_type=kind)["alt"] == pytest.approx(alt)


@pytest.mark.parametrize("lat,lon,ok", [
    (900_000_000, 1_800_000_000, True), (-900_000_000, -1_800_000_000, True), (900_000_001, 0, False), (-900_000_001, 0, False),
    (0, 1_800_000_001, False), (0, -1_800_000_001, False), (2 ** 31 - 1, 2 ** 31 - 1, False), (-(2 ** 31), 0, False)])
def test_impossible_position_is_unknown(tr, lat, lon, ok):
    a = one(tr, lat=lat, lon=lon)
    if ok:
        assert (a["lat"], a["lon"]) == (lat / 1e7, lon / 1e7) and a["dist"] is not None
    else:
        assert (a["lat"], a["lon"], a["dist"], a["alert"]) == (None, None, None, None)


@pytest.mark.parametrize("raw,text", [
    (b"ABC123\0", "ABC123"), (b"ABCDEFGH", "ABCDEFGH"), (b"ABCDEFGHI", "ABCDEFGHI"), (b"  TK1  \0", "TK1"), (b"\0JUNK", None), (b"", None),
    (b"   ", None), (b"A\x07B\nC\x1b", "ABC"), (b"AB\0CD", "AB")])
def test_callsign(tr, raw, text):
    assert one(tr, callsign=raw, flags=ALL)["callsign"] == text


@pytest.mark.parametrize("raw", [b"\xff\xfeAB\0\0", b"AB\x80\0"])
def test_callsign_that_is_not_ascii_does_not_break(tr, raw):
    msg = packet(flags=ALL)
    msg.callsign = raw
    tr.handle(msg)
    a = tr.state(own())["aircraft"][0]
    assert "AB" in a["callsign"] and "\0" not in a["callsign"]


def test_simulated_flag(tr):
    assert one(tr, flags=3 | m.ADSB_FLAGS_SIMULATED)["simulated"] is True


def test_newest_report_replaces_the_old_one(tr):
    one(tr, lat=100, flags=ALL, callsign=b"OLD")
    a = one(tr, lat=200, flags=1)
    assert a["lat"] == 200 / 1e7 and a["callsign"] is None and len(tr.state(own())["aircraft"]) == 1


def test_state_is_json_and_a_copy(tr):
    a = one(tr)
    json.dumps(tr.state({}), allow_nan=False)
    a["lat"] = 55
    assert tr.state(own())["aircraft"][0]["lat"] == 0


@pytest.mark.parametrize("kind", ["HEARTBEAT", "ATTITUDE", "COLLISION", "BAD_DATA"])
def test_other_messages_are_ignored(tr, kind):
    tr.handle(SimpleNamespace(get_type=lambda: kind))
    assert tr.state(own()) == {"aircraft": [], "receiving": False}


# ================================================================= setting
def test_off_stores_nothing_and_forgets(tr):
    one(tr)
    SETTINGS.force(adsb=False)
    assert tr.state(own()) is None
    tr.handle(packet(ICAO_address=2))
    assert tr.state(own()) is None
    SETTINGS.force(adsb=True)
    assert tr.state(own()) == {"aircraft": [], "receiving": False}


def test_clear(tr):
    one(tr)
    tr.clear()
    assert tr.state(own()) == {"aircraft": [], "receiving": False}


# ================================================================= age
@pytest.mark.parametrize("age,stale,there", [(0, False, True), (9.99, False, True), (10, True, True), (29.99, True, True), (30, None, False), (1e6, None, False)])
def test_age(tr, age, stale, there):
    one(tr)
    tr.now += age
    s = tr.state(own())
    assert len(s["aircraft"]) == there and s["receiving"] is there
    if there:
        assert s["aircraft"][0]["stale"] is stale and s["aircraft"][0]["age"] == pytest.approx(age, abs=0.051)


@pytest.mark.parametrize("tslc,there,stale", [(0, True, False), (9, True, False), (10, True, True), (29, True, True), (30, False, None), (255, False, None)])
def test_time_since_last_communication_counts(tr, tslc, there, stale):
    tr.handle(packet(tslc=tslc))
    s = tr.state(own())
    assert [a["stale"] for a in s["aircraft"]] == ([stale] if there else [])
    assert s["receiving"] is True                       # the receiver works, only this aircraft is silent


def test_repeated_report_of_a_silent_aircraft_expires(tr):
    """The receiver repeats its list; tslc grows, so the track must age and not stay fresh."""
    for i in range(30):
        tr.handle(packet(tslc=i))
        tr.now += 1
    assert tr.state(own())["aircraft"] == []


def test_new_report_makes_it_fresh_again(tr):
    one(tr)
    tr.now += 25
    assert one(tr)["stale"] is False
    tr.now += 9
    assert tr.state(own())["aircraft"][0]["stale"] is False


# ================================================================= alerts
@pytest.mark.parametrize("d,level", [(0, "critical"), (499, "critical"), (501, "warning"), (1999, "warning"), (2001, None), (50_000, None)])
@pytest.mark.parametrize("sign", [1, -1])
def test_horizontal_levels(tr, d, level, sign):
    a = one(tr, lat=sign * north(d), altitude=100_000)
    assert a["alert"] == level and a["dist"] == pytest.approx(d, abs=0.2)


@pytest.mark.parametrize("d,was,level", [
    (500, None, "warning"), (499.999, None, "critical"), (2000, None, None), (1999.999, None, "warning"),
    (500, "critical", "critical"), (549.9, "critical", "critical"), (550.1, "critical", "warning"), (549.9, "warning", "warning"),
    (2000, "warning", "warning"), (2199.9, "warning", "warning"), (2200.1, "warning", None), (2199.9, "critical", "warning"), (math.inf, "critical", None)])
def test_exact_limits_and_hysteresis(d, was, level):
    assert Traffic._alert({"alert": was, "alt": 100.0}, d, 100.0, False) == level


@pytest.mark.parametrize("dz,was,level", [(0, None, "critical"), (299.999, None, "critical"), (300, None, None), (300, "critical", "critical"),
                                          (329.9, "warning", "critical"), (330.1, "critical", None), (5000, "critical", None)])
@pytest.mark.parametrize("sign", [1, -1])
def test_vertical_limits(dz, was, level, sign):
    assert Traffic._alert({"alert": was, "alt": 1000.0 + sign * dz}, 10.0, 1000.0, False) == level


@pytest.mark.parametrize("theirs,mine", [(None, 100.0), (9000.0, None), (None, None)])
def test_unknown_altitude_is_the_dangerous_case(theirs, mine):
    assert Traffic._alert({"alert": None, "alt": theirs}, 10.0, mine, False) == "critical"


@pytest.mark.parametrize("was", [None, "warning", "critical"])
def test_stale_track_gives_no_alert(was):
    assert Traffic._alert({"alert": was, "alt": 100.0}, 0.0, 100.0, True) is None


@pytest.mark.parametrize("age,level", [(9.9, "critical"), (10, None), (20, None)])
def test_alert_ends_when_the_track_is_stale(tr, age, level):
    assert one(tr, altitude=100_000)["alert"] == "critical"
    tr.now += age
    assert tr.state(own())["aircraft"][0]["alert"] == level


def test_hysteresis_survives_new_reports(tr):
    levels = [one(tr, lat=north(d), altitude=100_000)["alert"] for d in (2100, 1900, 2100, 490, 540, 560, 540, 2150, 2250, 2100)]
    assert levels == [None, "warning", "warning", "critical", "critical", "warning", "warning", "warning", None, None]


def test_hysteresis_is_kept_per_aircraft(tr):
    one(tr, ICAO_address=1, lat=north(1900), altitude=100_000)
    assert one(tr, ICAO_address=2, lat=north(2100), altitude=100_000)["alert"] is None


def test_alert_follows_our_own_movement(tr):
    tr.handle(packet(lat=north(3000), altitude=100_000))
    level = lambda **k: tr.state(own(**k))["aircraft"][0]["alert"]      # noqa: E731
    assert [level(), level(lat=2500 / M_PER_DEG + 0.0001), level(alt=1000), level(lat=1.0)] == [None, "critical", None, None]


@pytest.mark.parametrize("o", [{}, {"lat": None, "lon": None}, {"lat": 0.0}, {"lon": 0.0}, {"lat": 0.0, "lon": None, "alt_amsl": 5}])
def test_own_position_unknown(tr, o):
    tr.handle(packet())
    a = tr.state(o)["aircraft"][0]
    assert a["dist"] is None and a["alert"] is None and a["lat"] == 0


@pytest.mark.parametrize("lon", [1799999000, -1799999000])
def test_alert_across_the_date_line(tr, lon):
    a = one(tr, own(lon=-lon / 1e7), lon=lon, altitude=100_000)
    assert a["dist"] == pytest.approx(22.2, abs=0.1) and a["alert"] == "critical"


def test_target_at_our_own_position_is_not_hidden(tr):
    """ArduPilot filters our own transponder by ICAO address; here a coincident target is always shown."""
    assert one(tr, altitude=100_000)["alert"] == "critical"


# ================================================================= capacity
def test_farthest_and_unlocated_aircraft_are_dropped_first(tr):
    tr.handle(SimpleNamespace(get_type=lambda: "GLOBAL_POSITION_INT", lat=0, lon=0))
    tr.handle(packet(ICAO_address=9999, flags=0))
    for i in range(1, 201):
        tr.handle(packet(ICAO_address=i, lat=i * 10_000))
    ids = {a["icao"] for a in tr.state(own())["aircraft"]}
    assert ids == set(range(1, 201))
    tr.handle(packet(ICAO_address=5000, lat=5))
    ids = {a["icao"] for a in tr.state(own())["aircraft"]}
    assert len(ids) == 200 and 5000 in ids and 200 not in ids


def test_nearest_is_kept_relative_to_the_moving_vehicle(tr):
    tr.handle(SimpleNamespace(get_type=lambda: "GLOBAL_POSITION_INT", lat=20_000_000, lon=0))
    for i in range(0, 201):
        tr.handle(packet(ICAO_address=i, lat=i * 100_000))
    ids = {a["icao"] for a in tr.state(own(lat=2.0))["aircraft"]}
    assert len(ids) == 200 and 0 not in ids and 200 in ids


def test_flood_of_addresses_is_bounded(tr):
    for i in range(1500):
        tr.handle(packet(ICAO_address=i, lat=i))
        assert len(tr._all) <= adsb.MAX_AIRCRAFT
    assert len(tr.state(own())["aircraft"]) == 200


def test_expired_aircraft_make_room(tr):
    for i in range(200):
        tr.handle(packet(ICAO_address=i))
    tr.now += 31
    tr.handle(packet(ICAO_address=777, lat=800_000_000))
    assert [a["icao"] for a in tr.state(own())["aircraft"]] == [777]


def test_reader_and_screen_at_the_same_time(tr):
    errors = []

    def feed(base):
        try:
            for i in range(300):
                tr.handle(packet(ICAO_address=base + i % 50))
        except Exception as e:      # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=feed, args=(b,)) for b in (0, 1000)]
    for t in ts:
        t.start()
    while any(t.is_alive() for t in ts):
        assert len(tr.state(own())["aircraft"]) <= 200
    assert errors == [] and len(tr.state(own())["aircraft"]) == 100
