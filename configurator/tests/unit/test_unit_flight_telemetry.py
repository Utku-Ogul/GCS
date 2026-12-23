"""app/flight.py — decoding of telemetry, the state shown on the flight screen, and the stream requests."""
import json
import math
import time

import pytest

from flight_rig import GCS, M, WALL, Rig      # before app.flight: selects MAVLink 2
from app import flight
from app.flight import SHOWN, STREAMS
from app.settings import SETTINGS


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def near(x, abs_=1e-9):
    return pytest.approx(x, rel=1e-6, abs=abs_)


# ------------------------------------------------------------------ ATTITUDE
@pytest.mark.parametrize("rad,deg", [(0, 0), (math.pi / 6, 30), (-math.pi / 6, -30), (math.pi, 180), (-math.pi / 2, -90), (0.01, 0.5729578)])
def test_roll_and_pitch_are_signed_degrees(rig, rad, deg):
    rig.feed("ATTITUDE", roll=rad, pitch=0.25)
    assert rig.f.t["roll"] == near(deg, 1e-5) and rig.f.t["pitch"] == near(math.degrees(0.25))
    rig.feed("ATTITUDE", roll=0.25, pitch=rad)
    assert rig.f.t["pitch"] == near(deg, 1e-5) and rig.f.t["roll"] == near(math.degrees(0.25))


@pytest.mark.parametrize("rad,deg", [(0, 0), (math.pi / 2, 90), (-math.pi / 2, 270), (3.0, 171.88734), (-3.0, 188.11266), (-0.01, 359.42704)])
def test_yaw_is_a_compass_angle(rig, rad, deg):
    rig.feed("ATTITUDE", yaw=rad)
    assert rig.f.t["yaw"] == near(deg, 1e-4)


def test_attitude_and_position_carry_the_time_of_arrival(rig):
    rig.feed("ATTITUDE")
    rig.now += 7
    rig.feed("GLOBAL_POSITION_INT")
    assert rig.f.t["att_time"] == pytest.approx(WALL) and rig.f.t["pos_time"] == pytest.approx(WALL + 7)


def test_recorded_time_is_used_during_a_replay(rig):
    msg = M.MAVLink_attitude_message(0, 0, 0, 0, 0, 0, 0)
    msg._timestamp = 1234.5
    rig.f.handle(msg)
    text = M.MAVLink_statustext_message(6, b"old")
    text._timestamp = 1235.5
    rig.f.handle(text)
    assert rig.f.t["att_time"] == 1234.5 and rig.f.messages[0]["t"] == 1235.5


# ------------------------------------------------------------------ GLOBAL_POSITION_INT
@pytest.mark.parametrize("lat,lon", [(41.0082376, 28.9783589), (-33.8688197, 151.2092955), (40.6892494, -74.0445004),
                                     (-54.8019121, -68.3029511), (0.0000001, -0.0000001), (90, 180), (-90, -180)])
def test_position_keeps_full_resolution_and_sign(rig, lat, lon):
    rig.feed("GLOBAL_POSITION_INT", lat=round(lat * 1e7), lon=round(lon * 1e7))
    assert rig.f.t["lat"] == pytest.approx(lat, abs=1e-9) and rig.f.t["lon"] == pytest.approx(lon, abs=1e-9)


@pytest.mark.parametrize("rel_mm,amsl_mm", [(0, 0), (12_345, 950_250), (-1_500, 98_000), (1, -430_000)])
def test_relative_and_sea_level_altitude_are_not_mixed_up(rig, rel_mm, amsl_mm):
    rig.feed("GLOBAL_POSITION_INT", relative_alt=rel_mm, alt=amsl_mm)
    assert rig.f.t["alt"] == pytest.approx(rel_mm / 1000) and rig.f.t["alt_amsl"] == pytest.approx(amsl_mm / 1000)


@pytest.mark.parametrize("vz_cms,up", [(150, -1.5), (-250, 2.5), (0, 0)])
def test_vertical_speed_is_positive_upwards(rig, vz_cms, up):
    """On the wire vz is positive down (NED)."""
    rig.feed("GLOBAL_POSITION_INT", vx=900, vy=-900, vz=vz_cms)
    assert rig.f.t["vz"] == pytest.approx(up)


@pytest.mark.parametrize("cdeg,deg", [(0, 0), (9000, 90), (35999, 359.99)])
def test_heading_in_centidegrees(rig, cdeg, deg):
    rig.feed("GLOBAL_POSITION_INT", hdg=cdeg)
    assert rig.f.t["heading"] == pytest.approx(deg)


def test_unknown_heading_keeps_the_last_one(rig):
    rig.feed("GLOBAL_POSITION_INT", hdg=65535)
    assert "heading" not in rig.f.t
    rig.feed("GLOBAL_POSITION_INT", hdg=12_300)
    rig.feed("GLOBAL_POSITION_INT", hdg=65535, relative_alt=5000)
    assert rig.f.t["heading"] == 123 and rig.f.t["alt"] == 5


# ------------------------------------------------------------------ VFR_HUD, NAV_CONTROLLER_OUTPUT, MISSION_CURRENT
def test_hud_values_are_not_swapped(rig):
    rig.feed("VFR_HUD", groundspeed=12.5, airspeed=15.25, climb=-1.5, throttle=43, heading=271, alt=900)
    t = rig.f.t
    assert (t["groundspeed"], t["airspeed"], t["climb"], t["throttle"], t["heading"]) == (12.5, 15.25, -1.5, 43, 271)
    assert "alt" not in t                         # VFR_HUD.alt is above sea level, "alt" is above home


def test_navigation_output(rig):
    rig.feed("NAV_CONTROLLER_OUTPUT", wp_dist=1234, target_bearing=-90, nav_bearing=17)
    assert rig.f.t["wp_dist"] == 1234 and rig.f.t["target_bearing"] == -90


@pytest.mark.parametrize("seq", [0, 1, 65535])
def test_current_waypoint(rig, seq):
    rig.feed("MISSION_CURRENT", seq=seq, total=9)
    assert rig.f.t["wp_current"] == seq and rig.f.raw["MISSION_CURRENT"]["total"] == 9


# ------------------------------------------------------------------ SYS_STATUS, GPS_RAW_INT, RC_CHANNELS
@pytest.mark.parametrize("field,wire,key,shown", [
    ("voltage_battery", 12_600, "voltage", 12.6), ("voltage_battery", 0, "voltage", 0), ("voltage_battery", 65_534, "voltage", 65.534),
    ("voltage_battery", 65_535, "voltage", None),
    ("current_battery", 1_550, "current", 15.5), ("current_battery", 0, "current", 0), ("current_battery", -1, "current", None),
    ("current_battery", -500, "current", -5), ("current_battery", -2, "current", -0.02),          # it is being charged; only -1 is unknown
    ("battery_remaining", 100, "battery", 100), ("battery_remaining", 1, "battery", 1), ("battery_remaining", 0, "battery", 0),
    ("battery_remaining", -1, "battery", None)])
def test_battery_units_and_unknown_values(rig, field, wire, key, shown):
    rig.feed("SYS_STATUS", **{field: wire})
    assert rig.f.t[key] == (None if shown is None else pytest.approx(shown))


def test_a_long_text_arrives_in_parts(rig):
    """GCS_Common.cpp: parts of exactly 50 characters with the same id. Each one was a line of its own and an alarm of its own."""
    text = "EKF3 lane switch 1 and the yaw was aligned again; " + "the second part of the text"
    for i in range(2):
        rig.feed("STATUSTEXT", severity=4, text=text[50 * i:50 * i + 50].encode(), id=9, chunk_seq=i)
    rig.feed("STATUSTEXT", severity=4, text=b"next", id=10, chunk_seq=0)
    rig.feed("STATUSTEXT", severity=4, text=b"lost its beginning", id=11, chunk_seq=1)
    rig.feed("STATUSTEXT", severity=4, text=b"short")
    assert [m["text"] for m in rig.f.messages] == [text, "next", "lost its beginning", "short"]


@pytest.mark.parametrize("params,asked", [({}, False), ({"GPS2_TYPE": 0.0}, False), ({"GPS2_TYPE": 1.0}, True), ({"GPS_TYPE2": 2.0}, True)])
def test_the_second_receiver_is_asked_for_and_shown(rig, params, asked):
    rig.v.params.update(params)
    rig.f.ensure_streams()
    assert (M.MAVLINK_MSG_ID_GPS2_RAW in [int(m.param1) for m in rig.of("COMMAND_LONG")]) is asked
    rig.feed("GPS2_RAW", fix_type=6, satellites_visible=10)
    assert (rig.f.t["fix2"], rig.f.t["sats2"]) == (6, 10) and "fix" not in rig.f.t


def test_battery_carries_its_time_of_arrival(rig):
    rig.feed("SYS_STATUS")
    rig.now += 8
    rig.feed("GLOBAL_POSITION_INT")
    assert rig.f.t["batt_time"] == pytest.approx(WALL) and rig.f.t["pos_time"] == pytest.approx(WALL + 8)


def test_battery_value_that_becomes_unknown_is_not_kept(rig):
    rig.feed("SYS_STATUS", voltage_battery=12_000, current_battery=100, battery_remaining=80)
    rig.feed("SYS_STATUS", voltage_battery=65_535, current_battery=-1, battery_remaining=-1)
    assert [rig.f.t[k] for k in ("voltage", "current", "battery")] == [None, None, None]


@pytest.mark.parametrize("field,wire,key,shown", [
    ("fix_type", 0, "fix", 0), ("fix_type", 3, "fix", 3), ("fix_type", 6, "fix", 6),
    ("satellites_visible", 0, "sats", 0), ("satellites_visible", 17, "sats", 17), ("satellites_visible", 254, "sats", 254),
    ("satellites_visible", 255, "sats", None),
    ("eph", 85, "hdop", 0.85), ("eph", 9999, "hdop", 99.99), ("eph", 65_535, "hdop", None)])
def test_gps_values_and_unknown_values(rig, field, wire, key, shown):
    rig.feed("GPS_RAW_INT", **{"epv": 4321, field: wire})
    assert rig.f.t[key] == (None if shown is None else pytest.approx(shown))


@pytest.mark.parametrize("wire,shown", [(0, 0), (120, 120), (254, 254), (255, None)])
def test_rssi(rig, wire, shown):
    rig.feed("RC_CHANNELS", rssi=wire)
    assert rig.f.t["rssi"] == shown


# ------------------------------------------------------------------ HOME_POSITION and distance
def test_home_position_units(rig):
    rig.feed("HOME_POSITION", latitude=-338_688_197, longitude=1_512_092_955, altitude=-12_345)
    assert rig.f.home == {"lat": pytest.approx(-33.8688197), "lon": pytest.approx(151.2092955), "alt": pytest.approx(-12.345)}


@pytest.mark.parametrize("a,b,metres", [
    ((40, 30), (40, 30), 0), ((40, 30), (41, 30), 111_195), ((0, 30), (0, 31), 111_195), ((60, 30), (60, 31), 55_597),
    ((0, 179.5), (0, -179.5), 111_195), ((-10, 5), (10, 5), 2_223_901), ((90, 0), (-90, 0), 20_015_087), ((0, 0), (0, 180), 20_015_087)])
def test_distance(a, b, metres):
    assert flight.distance_m(*a, *b) == pytest.approx(metres, rel=1e-4, abs=1e-6)
    assert flight.distance_m(*b, *a) == pytest.approx(metres, rel=1e-4, abs=1e-6)


def test_home_distance_needs_both_positions(rig):
    assert "home_dist" not in rig.f.state()["telemetry"]
    rig.feed("GLOBAL_POSITION_INT", lat=400_010_000, lon=300_000_000)
    assert "home_dist" not in rig.f.state()["telemetry"]
    rig.feed("HOME_POSITION", latitude=400_000_000, longitude=300_000_000)
    assert rig.f.state()["telemetry"]["home_dist"] == pytest.approx(111.19, abs=0.05)
    rig.f.t.pop("lat")
    assert "home_dist" not in rig.f.state()["telemetry"]


# ------------------------------------------------------------------ EKF_STATUS_REPORT
@pytest.mark.parametrize("flags,vel,pos,ok", [
    (16, 0, 0, True), (16, 0.99, 0.99, True), (0x33F, 0.1, 0.1, True),
    (0, 0, 0, False), (8, 0, 0, False), (0xFFFF & ~16, 0, 0, False),
    (16, 1.0, 0, False), (16, 0, 1.0, False), (16, 5, 0, False), (16, 0, 5, False),
    (0x8000 | 0x33F, 0.1, 0.1, False), (0x8010, 0, 0, False), (0x4010, 0, 0, True),          # 0x8000 = GPS glitching
    (16, math.nan, 0, False), (16, 0, math.nan, False), (16, math.inf, 0, False)])
def test_ekf_is_good_only_with_absolute_position_and_small_variances(rig, flags, vel, pos, ok):
    rig.feed("EKF_STATUS_REPORT", flags=flags, velocity_variance=vel, pos_horiz_variance=pos)
    assert rig.f.t["ekf_ok"] is ok


@pytest.mark.parametrize("field", ["compass_variance", "pos_vert_variance"])
@pytest.mark.parametrize("value,ok", [(0.99, True), (1.0, False), (1.8, False), (math.nan, False)])
def test_ekf_is_not_good_when_compass_or_height_is_rejected(rig, field, value, ok):
    rig.feed("EKF_STATUS_REPORT", flags=0x33F, **{field: value})
    assert rig.f.t["ekf_ok"] is ok


# ------------------------------------------------------------------ HEARTBEAT
@pytest.mark.parametrize("vtype,number,name", [
    (2, 0, "STABILIZE"), (2, 3, "AUTO"), (2, 4, "GUIDED"), (2, 5, "LOITER"), (2, 6, "RTL"), (2, 9, "LAND"), (2, 17, "BRAKE"),
    (13, 4, "GUIDED"), (14, 6, "RTL"), (4, 6, "RTL"),
    (1, 0, "MANUAL"), (1, 10, "AUTO"), (1, 11, "RTL"), (1, 15, "GUIDED"), (1, 5, "FBWA"), (1, 4, "ACRO"),
    (19, 21, "QRTL"), (20, 20, "QLAND"), (21, 18, "QHOVER"), (20, 15, "GUIDED")])
def test_mode_name_depends_on_the_vehicle_type(rig, vtype, number, name):
    rig.heartbeat(number, vtype=vtype, system_status=4)
    assert rig.f.mode == name and rig.f.custom_mode == number and rig.f.t["system_status"] == 4


@pytest.mark.parametrize("vtype,number", [(2, 99), (2, 12), (1, 9), (0, 4), (43, 4)])
def test_unknown_mode_is_shown_as_a_number(rig, vtype, number):
    rig.heartbeat(number, vtype=vtype)
    assert rig.f.mode == str(number) and rig.f.custom_mode == number


@pytest.mark.parametrize("comp,vtype,autopilot", [(154, 26, 8), (191, 18, 8), (190, 6, 8), (1, 2, 12), (1, 2, 0)])
def test_heartbeat_of_a_gimbal_companion_or_other_autopilot_does_not_change_the_mode(rig, comp, vtype, autopilot):
    rig.heartbeat(6, system_status=4)
    rig.heartbeat(0, vtype=vtype, autopilot=autopilot, comp=comp, system_status=1)
    assert (rig.f.mode, rig.f.custom_mode, rig.f.t["system_status"]) == ("RTL", 6, 4)


@pytest.mark.parametrize("autopilot", [0, 8, 12])
def test_recorded_heartbeat_of_a_companion_does_not_change_the_mode(rig, autopilot):
    """During a replay the messages do not pass the filter of Vehicle."""
    rig.f.handle(M.MAVLink_heartbeat_message(2, 3, 129, 6, 4, 3))
    rig.f.handle(M.MAVLink_heartbeat_message(18, autopilot, 0, 0, 1, 3))
    assert (rig.f.mode, rig.f.custom_mode, rig.f.t["system_status"]) == ("RTL", 6, 4)


@pytest.mark.parametrize("name,fields", [
    ("HEARTBEAT", dict(type=2, autopilot=3, custom_mode=9)), ("ATTITUDE", dict(roll=1.0)), ("GLOBAL_POSITION_INT", dict(lat=5)),
    ("SYS_STATUS", dict(voltage_battery=9000)), ("HOME_POSITION", dict(latitude=5)), ("COMMAND_ACK", dict(command=400)),
    ("STATUSTEXT", dict(text=b"other vehicle")), ("MISSION_ACK", dict(target_system=GCS))])
def test_messages_of_another_vehicle_are_ignored(rig, name, fields):
    rig.heartbeat(6)
    before = (dict(rig.f.t), rig.f.mode, rig.f.home, dict(rig.f.raw))
    rig.feed(name, sys=2, **fields)
    assert (rig.f.t, rig.f.mode, rig.f.home, rig.f.raw) == before
    assert not rig.f.acks and not rig.f.messages and not rig.f._mis


# ------------------------------------------------------------------ STATUSTEXT
@pytest.mark.parametrize("sev,name", list(enumerate(["EMERG", "ALERT", "CRIT", "ERR", "WARN", "NOTICE", "INFO", "DEBUG"])) + [(8, "DEBUG"), (255, "DEBUG")])
def test_severity_names(rig, sev, name):
    rig.feed("STATUSTEXT", severity=sev, text=b"PreArm: x")
    assert rig.f.messages == [{"t": pytest.approx(WALL), "sev": name, "text": "PreArm: x"}]


@pytest.mark.parametrize("raw,shown", [(b"a\nb\tc", "a b c"), (b"\x1b[31mred", "[31mred"), (b"x" * 50, "x" * 50), (b"", "")])
def test_text_is_cleaned(rig, raw, shown):
    rig.feed("STATUSTEXT", text=raw)
    assert rig.f.messages[-1]["text"] == shown


def test_last_200_messages_are_kept_and_40_shown(rig):
    for i in range(205):
        rig.feed("STATUSTEXT", text=str(i).encode())
    assert [m["text"] for m in rig.f.messages] == [str(i) for i in range(5, 205)]
    assert [m["text"] for m in rig.f.state()["messages"]] == [str(i) for i in range(165, 205)]


# ------------------------------------------------------------------ raw values
def test_status_values_hold_every_number_but_no_text_or_arrays(rig):
    rig.feed("VIBRATION", vibration_x=1.5, clipping_0=3)
    rig.feed("GPS_RAW_INT", lat=5, eph=100)
    rig.feed("BATTERY_STATUS", voltages=[4000] * 10, current_battery=77)
    rig.feed("STATUSTEXT", severity=4, text=b"hello")
    s = rig.f.status_values()
    assert s["VIBRATION.vibration_x"] == 1.5 and s["VIBRATION.clipping_0"] == 3 and s["GPS_RAW_INT.lat"] == 5
    assert s["BATTERY_STATUS.current_battery"] == 77 and s["STATUSTEXT.severity"] == 4
    assert "BATTERY_STATUS.voltages" not in s and "STATUSTEXT.text" not in s
    assert not any("mavpackettype" in k for k in s) and all(isinstance(x, (int, float)) for x in s.values())
    assert [k.split(".")[0] for k in s] == sorted(k.split(".")[0] for k in s)


def test_status_values_show_the_latest_message(rig):
    rig.feed("VIBRATION", vibration_x=1)
    rig.feed("VIBRATION", vibration_x=2)
    assert rig.f.status_values()["VIBRATION.vibration_x"] == 2


@pytest.mark.parametrize("name", ["PARAM_VALUE", "FILE_TRANSFER_PROTOCOL", "LOG_DATA", "LOG_ENTRY", "MISSION_ITEM_INT", "MISSION_ITEM"])
def test_bulk_transfers_are_not_in_the_status_list(rig, name):
    rig.feed(name)
    assert name not in rig.f.raw and rig.f.status_values() == {}


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("name,field", [("VFR_HUD", "airspeed"), ("ATTITUDE", "roll"), ("GIMBAL_DEVICE_ATTITUDE_STATUS", "angular_velocity_x")])
def test_one_value_that_is_not_a_number_does_not_stop_the_display(rig, name, field, bad):
    """NaN is the MAVLink way to say "unknown"; a gimbal sends it all the time."""
    rig.feed(name, **{field: bad})
    rig.feed("SYS_STATUS", voltage_battery=12_000)
    json.dumps(rig.f.state(request_streams=False), allow_nan=False)
    s = rig.f.status_values()
    json.dumps(s, allow_nan=False)
    assert s[f"{name}.{field}"] is None and s["SYS_STATUS.voltage_battery"] == 12_000
    assert rig.f.state()["telemetry"].get(field) is None and rig.f.state()["telemetry"]["voltage"] == 12


def test_reset_forgets_everything_of_the_old_vehicle(rig):
    rig.heartbeat(6)
    for name in ("ATTITUDE", "HOME_POSITION", "STATUSTEXT", "COMMAND_ACK"):
        rig.feed(name)
    rig.feed("MISSION_ACK", target_system=GCS)
    rig.f.ensure_streams()
    rig.f.last_mission = {"items": []}
    rig.f.reset()
    f = rig.f
    assert (f.t, f.raw, f.home, f.messages, f.acks, f.mode, f.custom_mode, f._mis, f.last_mission) == ({}, {}, None, [], {}, None, None, {}, None)
    rig.sent.clear()
    f.ensure_streams()
    assert rig.commands()                         # the next vehicle is asked for its streams


# ------------------------------------------------------------------ state()
def test_state(rig):
    rig.v.armed, rig.v.fw_version = True, "4.6.1"
    rig.heartbeat(4, armed=True)
    rig.feed("HOME_POSITION", latitude=10)
    s = rig.f.state()
    assert s["connected"] is True and s["armed"] is True and s["mode"] == "GUIDED" and s["firmware"] == "4.6.1"
    assert s["home"] == rig.f.home and s["modes"] == sorted(s["modes"])


@pytest.mark.parametrize("vtype,has,has_not", [(2, "LAND", "QRTL"), (None, "LAND", "QRTL"), (1, "FBWA", "LAND"), (20, "QRTL", "LAND")])
def test_offered_modes(rig, vtype, has, has_not):
    rig.v.vehicle_type = vtype
    modes = rig.f.state()["modes"]
    assert has in modes and has_not not in modes


def test_type_without_mode_table_offers_none(rig):
    rig.v.vehicle_type = 8
    assert rig.f.state()["modes"] == []


def test_state_is_a_copy(rig):
    rig.feed("ATTITUDE")
    rig.f.state()["telemetry"]["roll"] = 99
    assert rig.f.t["roll"] == 0


def test_observer_view_transmits_nothing(rig):
    rig.f.state(request_streams=False)
    assert rig.sent == []
    rig.f.state()
    assert rig.sent


# ------------------------------------------------------------------ stream requests
RATES = {"ATTITUDE": 15, "GLOBAL_POSITION_INT": 5, "VFR_HUD": 4, "SYS_STATUS": 2, "GPS_RAW_INT": 2, "NAV_CONTROLLER_OUTPUT": 2,
         "MISSION_CURRENT": 1, "EKF_STATUS_REPORT": 1, "RC_CHANNELS": 5, "HOME_POSITION": 0.5}


@pytest.mark.parametrize("name,hz", RATES.items())
def test_every_message_the_screen_needs_is_requested_in_microseconds(rig, name, hz):
    rig.f.ensure_streams()
    want = getattr(M, f"MAVLINK_MSG_ID_{name}")
    got = [m for m in rig.of("COMMAND_LONG") if m.param1 == want]
    assert got and all(m.param2 == pytest.approx(1e6 / hz, abs=1) for m in got)


def test_stream_requests_go_to_the_vehicle_only(rig):
    rig.v.target_system, rig.v.target_component = 7, 3
    rig.f.ensure_streams()
    assert {(m.command, m.target_system, m.target_component, m.confirmation) for m in rig.sent} == {(511, 7, 3, 0)}
    assert all(m.param2 > 0 and m.param3 == m.param4 == m.param5 == m.param6 == m.param7 == 0 for m in rig.sent)


@pytest.mark.parametrize("on", [True, False])
def test_traffic_reports_only_when_switched_on(rig, monkeypatch, on):
    monkeypatch.setattr(type(SETTINGS), "get", lambda self, key: on if key == "adsb" else pytest.fail(key))
    rig.f.ensure_streams()
    assert (M.MAVLINK_MSG_ID_ADSB_VEHICLE in [m.param1 for m in rig.sent]) is on


def _asked(rig):
    rig.sent.clear()
    rig.f.ensure_streams()
    return bool(rig.sent)


def test_nothing_is_requested_without_a_vehicle(rig):
    rig.v.last_heartbeat = rig.now - 5
    assert not _asked(rig)
    rig.v.last_heartbeat = rig.now - 4.9
    assert _asked(rig)


def test_request_is_repeated_until_the_attitude_arrives(rig):
    assert _asked(rig)
    rig.now += 2.9
    assert not _asked(rig)
    rig.now += 0.1
    assert _asked(rig) and not _asked(rig)


def test_no_new_request_while_everything_flows(rig):
    assert _asked(rig)
    for i in range(20):
        rig.now += 2.9
        for name in STREAMS:
            rig.feed(name, **({"time_boot_ms": i * 2900} if name == "ATTITUDE" else {}))
        assert not _asked(rig)
    rig.now += 3
    assert _asked(rig)


def _flow(rig, seconds, *without, step=0.5):
    """Everything arrives except the named messages. -> what is asked for in that time: [(second, message id)]"""
    asked, start = [], rig.now
    while rig.now - start < seconds:
        rig.now += step
        for name in STREAMS:
            if name not in without:
                rig.feed(name, **({"time_boot_ms": int((rig.now - 900) * 1000)} if name == "ATTITUDE" else {}))
        rig.sent.clear()
        rig.f.ensure_streams()
        asked += [(round(rig.now - start, 1), int(m.param1)) for m in rig.sent]
    return asked


@pytest.mark.parametrize("name", [n for n in STREAMS if n != "ATTITUDE"])          # without that one everything is asked for again
def test_a_request_that_got_lost_is_repeated(rig, name):
    """Found over a link that loses packets: no GPS and no EKF state for the whole flight, and so no GPS or EKF alarm either."""
    assert _asked(rig)
    asked = _flow(rig, 120, name)
    assert {i for _s, i in asked} == {getattr(M, f"MAVLINK_MSG_ID_{name}")}
    at = [s for s, _i in asked]
    assert at[0] <= max(3, 6 / STREAMS[name]) and 3 <= len(at) <= 8 and max(b - a for a, b in zip(at, at[1:])) <= 31      # more and more rarely
    assert _flow(rig, 60) == []                          # it came: nothing more is asked


def test_a_message_that_stops_later_is_asked_for_again(rig):
    assert _asked(rig) and _flow(rig, 30) == []
    assert _flow(rig, 5, "GPS_RAW_INT")[0] == (3.0, M.MAVLINK_MSG_ID_GPS_RAW_INT)


# ------------------------------------------------------------------ old values
def test_values_that_stop_are_named_with_their_age(rig):
    """Found with a vehicle that only sent heartbeats: the horizon and the altitude stood still and looked live."""
    _asked(rig)
    _flow(rig, 20)
    assert rig.f.state()["silent"] == {}
    _flow(rig, 4.5, "ATTITUDE", "GLOBAL_POSITION_INT")
    assert rig.f.state()["silent"] == {}
    _flow(rig, 5.5, "ATTITUDE", "GLOBAL_POSITION_INT")
    assert rig.f.state()["silent"] == {"attitude": 10.0, "position": 10.0}
    _flow(rig, 1)
    assert rig.f.state()["silent"] == {}


@pytest.mark.parametrize("key,name", SHOWN.items())
def test_each_shown_value_is_watched(rig, key, name):
    _asked(rig)
    _flow(rig, 5)
    _flow(rig, 12, name)
    assert rig.f.silent() == {key: 12.0}


def test_value_that_never_came_is_named_after_a_while(rig):
    _asked(rig)
    _flow(rig, 9.5, "GPS_RAW_INT", "EKF_STATUS_REPORT")
    assert rig.f.silent() == {}
    _flow(rig, 2, "GPS_RAW_INT", "EKF_STATUS_REPORT")
    assert rig.f.silent() == {"gps": None, "ekf": None}


def test_nothing_is_called_old_without_a_vehicle_or_after_its_restart(rig):
    _asked(rig)
    _flow(rig, 20)
    rig.now += 30
    assert set(rig.f.silent()) == set(SHOWN)
    rig.v.last_heartbeat = rig.now - 6                   # link lost: that is said already
    assert rig.f.silent() == {}
    rig.v.last_heartbeat = rig.now + 1e6
    rig.f.forget_boot()
    assert rig.f.silent() == {}


@pytest.mark.parametrize("attr,value", [("url", "other:"), ("target_system", 2)])
def test_another_vehicle_is_asked_at_once(rig, attr, value):
    assert _asked(rig)
    setattr(rig.v, attr, value)
    assert _asked(rig) and not _asked(rig)


@pytest.mark.parametrize("before,after,again", [(60_000, 900, True), (5_001, 0, True), (5_000, 0, False), (60_000, 59_990, False), (60_000, 60_050, False)])
def test_reboot_is_recognised_by_the_boot_clock(rig, before, after, again):
    """Packets that are a little out of order are no reboot."""
    assert _asked(rig)
    rig.feed("ATTITUDE", time_boot_ms=before)
    rig.feed("ATTITUDE", time_boot_ms=after)
    assert _asked(rig) is again


RESTARTS = [(60_000, 900, True), (5_001, 0, True), (5_000, 0, False), (60_000, 59_990, False), (60_000, 60_050, False), (2**32 - 3_600_000, 900, True),
            (2**32 - 96, 104, False), (2**32 - 60_000, 300_000, False)]


@pytest.mark.parametrize("before,after,restarted", RESTARTS)
def test_home_is_forgotten_after_a_restart_but_not_when_the_boot_clock_wraps(rig, before, after, restarted):
    rig.feed("HOME_POSITION", latitude=400_000_000)
    rig.feed("GLOBAL_POSITION_INT", lat=410_000_000)
    rig.feed("ATTITUDE", time_boot_ms=before)
    rig.feed("ATTITUDE", time_boot_ms=after)
    assert (rig.f.home is None) is restarted and rig.f.t["lat"] == 41


def test_reboot_from_here_forgets_home_streams_and_mission(rig):
    assert _asked(rig)
    rig.feed("HOME_POSITION", latitude=400_000_000)
    rig.f.last_mission = {"items": []}
    assert rig.f.forget_boot in rig.v.reboot_hooks
    rig.f.forget_boot()
    assert rig.f.home is None and rig.f.last_mission is None and _asked(rig)


def test_wall_clock_jump_does_not_disturb_the_streams(rig):
    assert _asked(rig)
    rig.feed("ATTITUDE")
    rig.wall_offset -= 1e6
    assert not _asked(rig)
    assert time.time() < WALL


# ------------------------------------------------------------------ a mode nobody asked for here
def test_a_mode_change_that_was_not_asked_for_is_reported(rig):
    rig.heartbeat(5, armed=True)
    assert rig.f.state()["foreign_mode"] is None                 # the first heartbeat is no change
    rig.heartbeat(6, armed=True)
    assert rig.f.state()["foreign_mode"] == {"n": 1, "from": "LOITER", "to": "RTL"}
    rig.heartbeat(6, armed=True)
    assert rig.f.state()["foreign_mode"]["n"] == 1
    rig.heartbeat(9, armed=True)
    assert rig.f.state()["foreign_mode"] == {"n": 2, "from": "RTL", "to": "LAND"}


def test_a_mode_change_of_our_own_or_on_the_ground_is_not_reported(rig):
    rig.heartbeat(5, armed=True)
    rig.on_send = lambda m: (rig.heartbeat(6, armed=True), rig.ack(m.command))
    rig.f.set_mode("RTL")
    assert rig.f.mode == "RTL" and rig.f.foreign_mode is None
    rig.heartbeat(5)
    assert rig.f.foreign_mode is None


def test_the_same_mode_long_after_our_command_is_somebody_else(rig):
    rig.heartbeat(5, armed=True)
    rig.on_send = lambda m: (rig.heartbeat(6, armed=True), rig.ack(m.command))
    rig.f.set_mode("RTL")
    rig.now += 60
    rig.heartbeat(5, armed=True); rig.heartbeat(6, armed=True)
    assert rig.f.foreign_mode == {"n": 2, "from": "LOITER", "to": "RTL"}
