"""app/paramfile.py: the .param file that Mission Planner, MAVProxy and this GCS exchange.

Everything written here ends up in a vehicle, so a value may never change on the way without anybody noticing.
"""
import math
import struct

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.paramfile import dumps, fmt, loads

NAMES = st.from_regex(r"[A-Z][A-Z0-9_]{0,15}", fullmatch=True)


def f32(x: float) -> float:
    """The value a parameter really has in the autopilot (32 bit float)."""
    return struct.unpack("<f", struct.pack("<f", x))[0]


# ---------------------------------------------------------------- fmt
@pytest.mark.parametrize("value,text", [
    (0, "0"), (-0.0, "0"), (1, "1"), (1.0, "1"), (-1.0, "-1"), (True, "1"), (0.1, "0.1"), (-0.25, "-0.25"), (14.4, "14.4"),
    (3.0000001, "3"), (0.135, "0.135"), (0.0036, "0.0036"), (65535, "65535"), (16777216.0, "16777216"),
    (4294967295.0, "4294967295"), (-2147483648.0, "-2147483648"), (f32(0.1), "0.1"), (f32(0.35), "0.35"), (f32(16.8), "16.8")])
def test_fmt_writes_the_shortest_plain_number(value, text):
    assert fmt(value) == text


@pytest.mark.parametrize("bit", range(32))
def test_fmt_keeps_every_bit_of_a_mask(bit):
    """Bit masks (LOG_BITMASK, ARMING_CHECK, SERVO_BLH_BDMASK) are integers: rounding to 6 digits would switch bits."""
    mask = (1 << bit) | 1
    assert int(fmt(float(mask))) == mask


@pytest.mark.parametrize("value", [1e-5, 1e-7, 2.5e-9, -4.2e-6])
def test_small_values_do_not_become_zero(value):
    assert float(fmt(value)) == pytest.approx(value, rel=1e-5)


def test_fmt_never_uses_a_decimal_comma_or_thousands_separator():
    for v in (1234.5, 1234567, 0.5, -99999.5):
        assert "," not in fmt(v) and " " not in fmt(v)


# ---------------------------------------------------------------- dumps
def test_dumps_is_sorted_one_parameter_per_line_and_ends_with_a_newline():
    assert dumps({"B": 2, "A": 1.5, "A_2": 3}) == "A,1.5\nA_2,3\nB,2\n"


def test_dumps_is_deterministic_for_any_insertion_order():
    a = {"X": 1, "Y": 2, "Z": 3}
    assert dumps(a) == dumps(dict(reversed(a.items())))


def test_header_lines_are_all_comments():
    text = dumps({"A": 1}, "Build: x\n\nATC_RAT_PIT_P,99\nlast")
    assert text.splitlines() == ["# Build: x", "# ATC_RAT_PIT_P,99", "# last", "A,1"]
    assert loads(text) == {"A": 1.0}


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r", "\u2028", "\x0b", "\x0c", "\x85"])
def test_no_kind_of_newline_in_the_header_can_inject_a_parameter(newline):
    """The header contains the name of the build, which the user (or a shared build file) chooses."""
    assert loads(dumps({"A": 1}, f"name{newline}ARMING_CHECK,0")) == {"A": 1.0}


@pytest.mark.parametrize("header", [None, ""])
def test_no_header(header):
    assert dumps({"A": 1}, header) == "A,1\n"


def test_empty_file_has_no_parameters():
    assert loads(dumps({})) == {} and loads(dumps({}, "only a header")) == {}


# ---------------------------------------------------------------- loads
@pytest.mark.parametrize("line", ["BATT_LOW_VOLT,14.4", "BATT_LOW_VOLT 14.4", "BATT_LOW_VOLT\t14.4", "BATT_LOW_VOLT, 14.4", "BATT_LOW_VOLT    14.4   ",
                                  "  BATT_LOW_VOLT,14.4", "BATT_LOW_VOLT , 14.4", "BATT_LOW_VOLT,14.4 # comment", "BATT_LOW_VOLT,14.4#comment",
                                  "BATT_LOW_VOLT,14.40000", "BATT_LOW_VOLT,1.44e1", "BATT_LOW_VOLT,1.44E+01", "BATT_LOW_VOLT,+14.4"])
@pytest.mark.parametrize("end", ["", "\n", "\r\n", "\r"])
def test_separators_comments_and_line_ends(line, end):
    assert loads(line + end) == {"BATT_LOW_VOLT": 14.4}


@pytest.mark.parametrize("text", ["", "\n\n", "   \n\t\n", "# A,1", "#A,1\r\n  # B,2", "#"])
def test_nothing_in_the_file(text):
    assert loads(text) == {}


def test_mission_planner_file():
    text = "#NOTE: 1/2/2026 3:04:05 PM Frame : quad\r\nACRO_BAL_PITCH,1\r\nATC_RAT_PIT_P,0.135\r\nRTL_ALT,1500\r\nRC8_OPTION,-1\r\n"
    assert loads(text) == {"ACRO_BAL_PITCH": 1.0, "ATC_RAT_PIT_P": 0.135, "RTL_ALT": 1500.0, "RC8_OPTION": -1.0}


def test_mavproxy_file_with_aligned_columns():
    assert loads("ACRO_BAL_PITCH   1.000000\nATC_RAT_PIT_P    0.135000\n") == {"ACRO_BAL_PITCH": 1.0, "ATC_RAT_PIT_P": 0.135}


@pytest.mark.parametrize("value,expected", [("1e-3", .001), ("-2.5E2", -250.0), (".5", .5), ("5.", 5.0), ("-0", 0.0)])
def test_number_notations(value, expected):
    assert loads(f"P,{value}") == {"P": expected}


def test_a_duplicate_takes_the_last_value_like_a_sequential_write():
    assert loads("A,1\nB,5\nA,2") == {"A": 2.0, "B": 5.0}


@pytest.mark.parametrize("line", ["A,abc", "A,0x10", "A,1.2.3", "A,--1", "A,1V"])
def test_an_unreadable_number_is_reported_and_not_skipped(line):
    with pytest.raises(ValueError):
        loads(f"B,1\n{line}\n")


def test_a_name_without_value_creates_no_parameter():
    assert loads("LONELY\nA,1") == {"A": 1.0}


def test_byte_order_mark_is_not_part_of_the_name():
    assert loads("\ufeffBATT_LOW_VOLT,14.4") == {"BATT_LOW_VOLT": 14.4}


@pytest.mark.parametrize("line", ["BATT_LOW_VOLT 14,4", "BATT_LOW_VOLT\t14,4", "BATT_LOW_VOLT,14,4"])
def test_decimal_comma_is_not_silently_truncated(line):
    try:
        got = loads(line)
    except ValueError:
        return                      # refusing the line is also right
    assert got["BATT_LOW_VOLT"] == 14.4


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999"])
def test_values_that_are_no_number_are_refused(value):
    with pytest.raises(ValueError):
        loads(f"ATC_RAT_PIT_P,{value}")


# ---------------------------------------------------------------- round trip
@given(st.dictionaries(NAMES, st.integers(-2**31, 2**32 - 1), max_size=20), st.text(max_size=60))
@settings(max_examples=150, deadline=None)
def test_integer_parameters_survive_exactly(params, header):
    assert loads(dumps(params, header)) == params


@given(st.dictionaries(NAMES, st.floats(width=32, allow_nan=False, allow_infinity=False), max_size=20))
@settings(max_examples=150, deadline=None)
def test_no_parameter_is_lost_and_values_stay_close(params):
    back = loads(dumps(params))
    assert back.keys() == params.keys()
    for k, v in params.items():
        assert math.isclose(back[k], v, rel_tol=5.1e-6, abs_tol=0)


@pytest.mark.parametrize("value", [101325.43, 1234567.5, 0.1234567, 180.12345])
def test_float_parameters_survive_a_backup_exactly(value):
    v = f32(value)
    assert f32(loads(dumps({"P": v}))["P"]) == v
