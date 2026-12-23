"""app/logs.py: summarize(). The logs are written here in the DataFlash binary format (FMT records, 0xA3 0x95 headers)."""
import json
import math
import struct

import pytest

from app.logs import summarize

FMT = 0x80
CODES = {"Q": "Q", "f": "f", "B": "B", "H": "H", "I": "I", "Z": "64s", "N": "16s", "n": "4s", "M": "B", "h": "h"}
TYPES = {                       # name: (id, format, columns), as in ArduCopter 4.5-4.7
    "GPS": (130, "QBBIHB", "TimeUS,I,Status,GMS,GWk,NSats"),
    "MSG": (131, "QZ", "TimeUS,Message"),
    "MODE": (132, "QMBB", "TimeUS,Mode,ModeNum,Rsn"),
    "BAT": (133, "QBfff", "TimeUS,Inst,Volt,Curr,CurrTot"),
    "CTUN": (134, "Qff", "TimeUS,ThI,Alt"),
    "BARO": (135, "Qf", "TimeUS,Alt"),
    "ERR": (136, "QBB", "TimeUS,Subsys,ECode"),
    "VIBE": (137, "QBfffI", "TimeUS,IMU,VibeX,VibeY,VibeZ,Clip"),
    "IMU": (138, "Qf", "TimeUS,GyrX"),
}


def record(kind, body):
    return b"\xa3\x95" + bytes([kind]) + body


def log(*rows, types=TYPES):
    """rows: (seconds, name, values...)"""
    out = record(FMT, struct.pack("<BB4s16s64s", FMT, 89, b"FMT", b"BBnNZ", b"Type,Length,Name,Format,Columns"))
    for name, (i, fmt, cols) in types.items():
        size = 3 + struct.calcsize("<" + "".join(CODES[c] for c in fmt))
        out += record(FMT, struct.pack("<BB4s16s64s", i, size, name.encode(), fmt.encode(), cols.encode()))
    for t, name, *v in rows:
        i, fmt, _cols = types[name]
        v = [x.encode() if isinstance(x, str) else x for x in v]
        out += record(i, struct.pack("<" + "".join(CODES[c] for c in fmt), round(t * 1e6), *v))
    return out


@pytest.fixture
def summary(tmp_path):
    def run(*rows, raw=None, **kw):
        p = tmp_path / "a.bin"
        p.write_bytes(log(*rows, **kw) if raw is None else raw)
        return summarize(p)
    return run


COPTER = (0, "MSG", "ArduCopter V4.6.0 (3fc7011a)")


def test_normal_flight(summary):
    s = summary(COPTER, (1, "MODE", 0, 0, 1), (2, "GPS", 0, 3, 1000, 2300, 12), (3, "BAT", 0, 16.8, 5.0, 10), (4, "CTUN", 0.5, 12.34),
                (5, "VIBE", 0, 1.0, 2.0, 3.0, 0), (6, "MODE", 5, 5, 1), (7, "BAT", 0, 14.236, 31.26, 812.6), (8, "CTUN", 0.5, 7.0),
                (9, "GPS", 0, 3, 2000, 2300, 17), (10, "GPS", 0, 3, 3000, 2300, 9), (61.5, "MODE", 9, 9, 1))
    assert s == {"duration_s": 61.5, "max_alt_m": 12.3, "min_voltage": 14.24, "max_current": 31.3, "used_mah": 813,
                 "batteries": [{"n": 1, "min_voltage": 14.24, "max_current": 31.3, "used_mah": 813}],
                 "modes": ["STABILIZE", "LOITER", "LAND"], "errors": [], "messages": [], "vibe_max": [1.0, 2.0, 3.0], "clip": 0, "max_sats": 17,
                 "vehicle": "ArduCopter V4.6.0 (3fc7011a)", "records": 12, "notes": []}


def test_no_records(summary):
    s = summary()
    assert s["duration_s"] == 0 and s["records"] == 0 and s["notes"] == [] and s["modes"] == []
    assert [s[k] for k in ("max_alt_m", "min_voltage", "max_current", "used_mah", "vehicle")] == [None] * 5      # unknown, not zero


def test_other_records_are_not_counted(summary):
    assert summary(COPTER, (1, "IMU", 0.1), (2, "IMU", 0.1))["records"] == 1


@pytest.mark.parametrize("alts,want", [([-5.0, -2.0, -9.0], -2.0), ([0.0], 0.0), ([1.0, 120.06, 3.0], 120.1)])
def test_maximum_altitude(summary, alts, want):
    assert summary(COPTER, *[(i, "CTUN", 0, a) for i, a in enumerate(alts)])["max_alt_m"] == want


@pytest.mark.parametrize("volts,want", [([16.0, 0.0, 15.0], 15.0), ([1.0], None), ([1.01], 1.01), ([0.0], None), ([12.0, 13.0], 12.0)])
def test_minimum_voltage_ignores_an_unplugged_battery(summary, volts, want):
    assert summary(COPTER, *[(i, "BAT", 0, v, 1, 1) for i, v in enumerate(volts)])["min_voltage"] == want


def test_battery_monitor_without_a_current_sensor(summary):
    s = summary(COPTER, (1, "BAT", 0, 16.0, math.nan, math.nan), (2, "BAT", 0, 14.0, math.nan, math.nan), (3, "ERR", 6, 1))
    assert s["min_voltage"] == 14.0 and s["max_current"] is None and s["used_mah"] is None and len(s["errors"]) == 1


@pytest.mark.parametrize("name,key,values", [("CTUN", "max_alt_m", [(0, math.nan), (0, 25.0)]),
                                             ("BAT", "max_current", [(0, 16.0, math.nan, 1), (0, 16.0, 25.0, 1)])])
def test_nan_does_not_hide_the_maximum(summary, name, key, values):
    s = summary(COPTER, *[(i, name, *v) for i, v in enumerate(values)])
    json.dumps(s, allow_nan=False)
    assert s[key] == 25.0


def test_same_mode_twice_is_listed_once(summary):
    modes = [0, 0, 5, 5, 0, 6]
    assert summary(COPTER, *[(i, "MODE", x, x, 1) for i, x in enumerate(modes)])["modes"] == ["STABILIZE", "LOITER", "STABILIZE", "RTL"]


def test_plane_modes_use_plane_names(summary):
    s = summary((0, "MSG", "ArduPlane V4.6.0"), (1, "MODE", 10, 10, 1), (2, "MODE", 11, 11, 1))
    assert s["modes"] == ["AUTO", "RTL"] and s["vehicle"] == "ArduPlane V4.6.0"


@pytest.mark.parametrize("texts,want", [(["ArduRover V4.6"], "ArduRover V4.6"), (["ArduSub V4.6"], "ArduSub V4.6"),
                                        (["ChibiOS: 123", "ArduCopter V4.6", "ArduCopter V9"], "ArduCopter V4.6"), (["Frame: QUAD/X"], None)])
def test_vehicle_text(summary, texts, want):
    assert summary(*[(i, "MSG", t) for i, t in enumerate(texts)])["vehicle"] == want


@pytest.mark.parametrize("text,kept", [
    ("PreArm: bad compass", True), ("Crash: Disarming", True), ("EKF3 lane switch 1", True), ("Radio Failsafe", True), ("GPS Glitch or lost", True),
    # ArduCopter/crash_check.cpp, AP_BattMonitor.cpp, AP_NavEKF3, ArduCopter/events.cpp, AP_Arming.cpp
    ("Potential Thrust Loss (1)", True), ("Battery 1 is low 10.40V used 142 mAh", True), ("Battery 2 is critical 10.10V used 900 mAh", True),
    ("Yaw Imbalance 80%", True), ("SmartRTL Unavailable, Trying RTL Mode", True), ("EKF3 IMU0 stopped aiding", True), ("GPS 1: not healthy", True),
    ("Parachute: Released", True), ("Hard landing detected", True), ("Vibration compensation ON", True), ("No RC Receiver", True),
    ("EKF3 IMU0 initialised", False), ("EKF3 IMU0 tilt alignment complete", False), ("EKF3 IMU0 is using GPS", False), ("EKF3 IMU0 origin set", False),
    ("GPS 1: detected u-blox", False), ("RCOut: PWM:1-14", False), ("Barometer 1 calibration complete", False), ("Glow plug allowed", False),
    ("EMERGENCY stop", True), ("Warning: low", True), ("Internal ERROR 0x1", True), ("Mission: 3 WP", False), ("Frame: QUAD/X", False)])
def test_important_messages(summary, text, kept):
    assert summary((0, "MSG", text))["messages"] == ([text] if kept else [])


def test_errors_are_listed_and_counted(summary):
    s = summary(COPTER, *[(i, "ERR", 6, i) for i in range(45)])
    assert len(s["errors"]) == 40 and s["errors"][-1] == "Battery failsafe (subsystem 6, code 44)"          # the crash is at the end
    assert any(n.startswith("44 error records") for n in s["notes"]) and any(n.startswith("4 earlier error") for n in s["notes"])


@pytest.mark.parametrize("subsys,code,shown", [
    (3, 0, []), (16, 0, []), (12, 1, ["Crash check (subsystem 12, code 1)"]), (25, 1, ["Loss of thrust (subsystem 25, code 1)"]),
    (10, 0, ["Flight mode refused (subsystem 10, code 0)"]), (99, 2, ["Subsystem 99 code 2"])])
def test_errors_have_names_and_resolved_is_none(summary, subsys, code, shown):
    assert summary(COPTER, (1, "ERR", subsys, code))["errors"] == shown


def test_highest_altitude_of_a_plane(summary):
    """CTUN of ArduPlane has no altitude."""
    types = {**TYPES, "CTUN": (134, "Qff", "TimeUS,NavRoll,Roll"), "POS": (139, "Qff", "TimeUS,Alt,RelHomeAlt")}
    assert summary((1, "CTUN", 1.0, 2.0), (2, "POS", 938.0, 40.04), (3, "POS", 930.0, 12.0), types=types)["max_alt_m"] == 40.0
    assert summary((1, "CTUN", 0.5, 12.0), (2, "POS", 938.0, 40.0), types={**TYPES, "POS": types["POS"]})["max_alt_m"] == 12.0


def test_lists_are_limited(summary):
    s = summary(COPTER, *[(i, "MSG", f"error {i}") for i in range(70)], *[(100 + i, "MODE", i % 2, i % 2, 1) for i in range(60)])
    assert len(s["messages"]) == 60 and len(s["modes"]) == 40 and s["messages"][-1] == "error 69" and any("10 earlier" in n for n in s["notes"])


def test_repeated_message_takes_one_line(summary):
    """The same PreArm text every 30 s must not push out what happened later in the flight."""
    s = summary(COPTER, *[(i, "MSG", "PreArm: bad compass") for i in range(200)], (300, "MSG", "Crash: Disarming"))
    assert s["messages"] == ["PreArm: bad compass (\u00d7 200)", "Crash: Disarming"]


def test_batteries_are_not_mixed(summary):
    """BAT.Inst: battery 1 was emptied to 10.4 V, the second monitor watches a 5 V supply."""
    s = summary(COPTER, (1, "BAT", 0, 12.6, 5.0, 10), (2, "BAT", 1, 5.0, 1.0, 5), (3, "BAT", 0, 10.4, 20.0, 753), (4, "BAT", 1, 4.12, 1.5, 55))
    assert (s["min_voltage"], s["max_current"], s["used_mah"]) == (10.4, 20.0, 753)
    assert s["batteries"] == [{"n": 1, "min_voltage": 10.4, "max_current": 20.0, "used_mah": 753}, {"n": 2, "min_voltage": 4.12, "max_current": 1.5, "used_mah": 55}]


@pytest.mark.parametrize("x,y,z,clip,notes", [(30, 0, 0, 0, 0), (30.1, 0, 0, 0, 1), (0, 31, 0, 0, 1), (0, 0, 31, 0, 1), (1, 1, 1, 1, 1), (60, 60, 60, 9, 2)])
def test_vibration_and_clipping_notes(summary, x, y, z, clip, notes):
    s = summary(COPTER, (1, "VIBE", 0, x, y, z, clip), (2, "VIBE", 1, 0, 0, 0, 0))
    assert len(s["notes"]) == notes and s["clip"] == clip and s["vibe_max"] == pytest.approx([x, y, z], abs=0.05)


def test_vibration_axes_have_their_own_maximum(summary):
    assert summary(COPTER, (1, "VIBE", 0, 9, 1, 1, 0), (2, "VIBE", 1, 1, 8, 1, 3), (3, "VIBE", 0, 1, 1, 7, 1))["vibe_max"] == [9, 8, 7]


def test_old_clip_column(summary):
    types = {**TYPES, "VIBE": (137, "QfffIII", "TimeUS,VibeX,VibeY,VibeZ,Clip0,Clip1,Clip2")}
    assert summary(COPTER, (1, "VIBE", 1, 1, 1, 4, 0, 0), types=types)["clip"] == 4


def test_duration_does_not_depend_on_the_start_time(summary):
    assert summary((1000, "MSG", "a"), (1090.04, "MSG", "b"))["duration_s"] == 90.0


def test_log_without_altitude_column(summary):
    types = {**TYPES, "CTUN": (134, "Qff", "TimeUS,NavRoll,Roll")}
    assert summary((0, "MSG", "ArduPlane V4.6.0"), (1, "CTUN", 1, 45), (2, "BARO", 80), types=types)["max_alt_m"] is None


@pytest.mark.parametrize("cut", [1, 3, 10, 40])
def test_cut_off_log_keeps_what_is_there(summary, cut):
    raw = log(COPTER, (1, "CTUN", 0, 5.0), (2, "CTUN", 0, 50.0), (3, "MSG", "the end of the log is missing"))
    s = summary(raw=raw[:-cut])
    assert s["max_alt_m"] == 50.0 and s["records"] == 3


@pytest.mark.parametrize("hole", [bytes(90), b"\xff" * 90, b"\xa3" * 90])
def test_hole_inside_the_log_does_not_lose_the_rest(summary, hole):
    a = log(COPTER, (1, "CTUN", 0, 5.0))
    raw = a + hole + log((2, "CTUN", 0, 50.0))
    assert summary(raw=raw)["max_alt_m"] == 50.0


def test_empty_file_is_an_error_not_an_empty_flight(summary):
    with pytest.raises(ValueError):
        summary(raw=b"")


def test_result_is_json(summary):
    json.dumps(summary(COPTER, (1, "BAT", 0, 12, 1, 1)), allow_nan=False)
