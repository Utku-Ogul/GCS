"""Firmware version detection, renamed parameters and validation against the parameter lists (4.5 / 4.6 / 4.7)."""
import json
import math

import pytest

from app import versions as v
from app.i18n import LANG

ALL = ["4.5", "4.6", "4.7"]


def test_shipped_versions():
    assert v.available_versions() == ALL and v.DEFAULT_VERSION == "4.7"


# ---------------------------------------------------------------- parsing and choosing
@pytest.mark.parametrize("text,expected", [("4.7", (4, 7)), ("4.7.0", (4, 7)), ("4.7.0-dev", (4, 7)), ("4.6.3", (4, 6)), ("v4.5.7", (4, 5)),
                                           ("  v4.6", (4, 6)), ("4.7 (abc123)", (4, 7)), ("4.10.1", (4, 10)), ("10.0", (10, 0))])
def test_version_text(text, expected):
    assert v._vt(text) == expected


@pytest.mark.parametrize("text", ["", " ", "4", "v4", "four.seven", ".7", "4.", "x4.7", "ArduCopter 4.7", "123.4", "-4.7", "4,7", None, [4, 7]])
def test_invalid_version_text(text):
    with pytest.raises(ValueError, match="Invalid firmware version"):
        v._vt(text)


def test_error_message_is_cut_and_translated():
    with pytest.raises(ValueError) as e:
        v._vt("z" * 1000)
    assert len(str(e.value)) < 100
    token = LANG.set("tr")
    try:
        with pytest.raises(ValueError) as t:
            v._vt("z" * 1000)
    finally:
        LANG.reset(token)
    assert str(t.value) != str(e.value)


@pytest.mark.parametrize("reported,chosen", [
    (None, "4.7"), ("", "4.7"),
    ("4.5.0", "4.5"), ("4.5.7", "4.5"), ("4.5.99", "4.5"), ("4.6.0", "4.6"), ("4.6.0-dev", "4.6"), ("4.6.3", "4.6"), ("4.7.0", "4.7"),
    ("4.7.0-dev", "4.7"), ("4.7.1", "4.7"),
    ("4.8.0-dev", "4.7"), ("4.10.0", "4.7"), ("5.0.0", "4.7"),
    ("4.4.4", "4.5"), ("4.0.0", "4.5"), ("3.6.12", "4.5"), ("0.0.0", "4.5")])
def test_closest_version(reported, chosen):
    assert v.closest_version(reported) == chosen


def test_closest_version_of_garbage_is_an_error_not_a_guess():
    with pytest.raises(ValueError):
        v.closest_version("unknown")


def fake_meta(tmp_path, monkeypatch, *names):
    for n in names:
        (tmp_path / n).write_text(json.dumps({"params": {"X": {"h": n}}}), encoding="utf-8")
    monkeypatch.setattr(v, "META_DIR", tmp_path)


def test_versions_are_ordered_by_number_not_by_text(tmp_path, monkeypatch):
    fake_meta(tmp_path, monkeypatch, "copter-4.10.json", "copter-4.9.json", "plane-3.0.json", "copter-5.0.json", "readme.txt")
    assert v.available_versions() == ["4.9", "4.10", "5.0"]
    assert v.closest_version("4.11") == "4.10" and v.closest_version(None) == "5.0"         # default not present: newest


@pytest.fixture
def fresh_cache():
    v.metadata.cache_clear()
    yield
    v.metadata.cache_clear()


def test_metadata_picks_the_file_of_the_vehicle(tmp_path, monkeypatch, fresh_cache):
    fake_meta(tmp_path, monkeypatch, "copter-4.7.json", "plane-4.7.json")
    assert v.metadata("4.7")["X"]["h"] == "copter-4.7.json" and v.metadata("4.7", "plane")["X"]["h"] == "plane-4.7.json"
    assert v.metadata("9.9") == {} and v.metadata("9.9", "plane") == {}


@pytest.mark.parametrize("version", ALL)
@pytest.mark.parametrize("vehicle,probe", [("copter", "FRAME_CLASS"), ("plane", "Q_ENABLE")])
def test_shipped_metadata_is_complete(version, vehicle, probe):
    meta = v.metadata(version, vehicle)
    assert len(meta) > 3000 and probe in meta
    assert all(len(e["r"]) == 2 for e in meta.values() if "r" in e)


# ---------------------------------------------------------------- renames
@pytest.mark.parametrize("canon,old,before,factor", v.RENAMES, ids=[r[0] for r in v.RENAMES])
def test_every_rename_in_both_directions_at_the_boundary(canon, old, before, factor):
    previous = {"4.6": "4.5.99", "4.7": "4.6.99"}[before]
    assert v.to_version(canon, 2.0, previous) == (old, 2.0 * factor)
    assert v.to_version(canon, 2.0, before) == (canon, 2.0)
    assert v.to_version(canon, 2.0, before + ".0-dev") == (canon, 2.0)
    assert v.to_version(old, 2.0 * factor, previous) == (old, 2.0 * factor)
    assert v.to_version(old, 2.0 * factor, before) == (canon, 2.0)


def test_rename_table_is_unambiguous():
    canons, olds = [r[0] for r in v.RENAMES], [r[1] for r in v.RENAMES]
    assert len(canons) == len(set(canons)) and len(olds) == len(set(olds)) and not set(canons) & set(olds)
    assert all(f > 0 for *_x, f in v.RENAMES)


@pytest.mark.parametrize("version", ALL)
def test_translated_names_exist_in_the_parameter_list_of_that_version(version):
    both = {**v.metadata(version, "plane"), **v.metadata(version, "copter")}
    missing = [n for c, *_x in v.RENAMES for n in [v.to_version(c, 1.0, version)[0]] if n not in both]
    assert missing == []


@pytest.mark.parametrize("name,value,version,expected", [
    ("RTL_ALT_M", 30, "4.6", ("RTL_ALT", 3000)), ("RTL_ALT", 3000, "4.7", ("RTL_ALT_M", 30)), ("RTL_ALT_M", 30, "4.7", ("RTL_ALT_M", 30)),
    ("RTL_ALT", 3000, "4.6", ("RTL_ALT", 3000)), ("RTL_ALT_FINAL_M", 0, "4.5", ("RTL_ALT_FINAL", 0)),
    ("WP_SPD", 5, "4.6", ("WPNAV_SPEED", 500)), ("WPNAV_SPEED", 750, "4.7", ("WP_SPD", 7.5)),
    ("ATC_ACC_P_MAX", 1100, "4.6", ("ATC_ACCEL_P_MAX", 110000)), ("ATC_ACCEL_Y_MAX", 27000, "4.7", ("ATC_ACC_Y_MAX", 270)),
    ("RNGFND1_MAX", 40, "4.6", ("RNGFND1_MAX_CM", 4000)), ("RNGFND2_MIN_CM", 20, "4.7", ("RNGFND2_MIN", 0.2)),
    ("RNGFND1_GNDCLR", 0.1, "4.5", ("RNGFND1_GNDCLEAR", 10)),
    ("MAV_SYSID", 2, "4.6", ("SYSID_THISMAV", 2)), ("SYSID_MYGCS", 255, "4.7", ("MAV_GCS_SYSID", 255)),
    ("MAV1_EXTRA1", 4, "4.6", ("SR0_EXTRA1", 4)), ("SR1_POSITION", 2, "4.7", ("MAV2_POSITION", 2)), ("SR6_ADSB", 1, "4.7", ("MAV7_ADSB", 1)),
    ("GPS1_TYPE", 1, "4.5", ("GPS_TYPE", 1)), ("GPS2_TYPE", 1, "4.5", ("GPS_TYPE2", 1)), ("GPS_TYPE2", 9, "4.6", ("GPS2_TYPE", 9)),
    ("GPS2_POS_Z", -0.1, "4.5", ("GPS_POS2_Z", -0.1)), ("GPS1_CAN_NODEID", 5, "4.5", ("GPS_CAN_NODEID1", 5)),
    ("GPS2_MB_OFS_X", 0.5, "4.5", ("GPS_MB2_OFS_X", 0.5))])
def test_names_and_units(name, value, version, expected):
    got = v.to_version(name, value, version)
    assert got[0] == expected[0] and got[1] == pytest.approx(expected[1])


@pytest.mark.parametrize("name", ["FENCE_ENABLE", "rtl_alt_m", "RTL_ALT_M ", "", "UNKNOWN"])
def test_other_names_are_untouched(name):
    for version in ALL:
        assert v.to_version(name, 12.5, version) == (name, 12.5)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), 0.0, -1e30])
def test_unit_change_keeps_sign_and_infinity(value):
    assert v.to_version("RTL_ALT_M", value, "4.6")[1] == value * 100
    assert v.to_version("RTL_ALT", value, "4.7")[1] == value / 100


def test_nan_stays_nan():
    assert math.isnan(v.to_version("RTL_ALT_M", float("nan"), "4.6")[1])


def test_translation_with_an_invalid_version_fails():
    with pytest.raises(ValueError):
        v.to_version("RTL_ALT_M", 1, "latest")


# ---------------------------------------------------------------- validate
META = {"R": {"r": [5, 10]}, "V": {"v": {"0": "a", "2": "b", "-1": "c"}}, "B": {"b": {"0": "x", "3": "y"}},
        "RV": {"r": [0, 1], "v": {"0": "off"}}, "VB": {"v": {"0": "none"}, "b": {"0": "x", "1": "y"}}, "N": {}}


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(v, "metadata", lambda version, vehicle="copter": META)


def levels(name, value):
    return [i["level"] for i in v.validate(name, value, "4.7")]


@pytest.mark.parametrize("value,ok", [(5, True), (10, True), (7.5, True), (4.999, False), (10.001, False), (-5, False),
                                      (float("inf"), False), (float("-inf"), False), (float("nan"), False)])
def test_range_borders(small, value, ok):
    assert levels("R", value) == ([] if ok else ["soft"])


@pytest.mark.parametrize("value,ok", [(0, True), (2, True), (2.0, True), (-1, True), (1, False), (3, False), (2.5, True)])
def test_listed_options(small, value, ok):
    assert levels("V", value) == ([] if ok else ["soft"])


@pytest.mark.parametrize("value,ok", [(0, True), (1, True), (8, True), (9, True), (2, False), (4, False), (16, False), (11, False), (1.5, True), (-1, False)])
def test_bit_mask(small, value, ok):
    assert levels("B", value) == ([] if ok else ["soft"])


def test_range_wins_over_options_and_both_checks_can_apply(small):
    assert levels("RV", 1) == [] and levels("VB", 4) == ["soft", "soft"] and levels("N", 1e9) == []


@pytest.mark.parametrize("vehicle,firmware", [("copter", "ArduCopter"), ("plane", "ArduPlane")])
def test_unknown_parameter_is_an_error_naming_firmware_and_version(vehicle, firmware):
    issues = v.validate("NOT_A_PARAM", 1, "4.6", vehicle)
    assert [i["level"] for i in issues] == ["error"]
    assert all(t in issues[0]["msg"] for t in ("NOT_A_PARAM", "4.6", firmware))


@pytest.mark.parametrize("name,version,vehicle,exists", [
    ("RTL_ALT_M", "4.7", "copter", True), ("RTL_ALT_M", "4.6", "copter", False), ("RTL_ALT", "4.6", "copter", True),
    ("Q_ENABLE", "4.7", "plane", True), ("Q_ENABLE", "4.7", "copter", False), ("FRAME_CLASS", "4.7", "plane", False)])
def test_existence_per_version_and_vehicle(name, version, vehicle, exists):
    assert any(i["level"] == "error" for i in v.validate(name, 1, version, vehicle)) is not exists


def test_range_message_shows_the_borders(small):
    assert "[5, 10]" in v.validate("R", 11, "4.7")[0]["msg"]


@pytest.mark.parametrize("name,value", [("MOT_SPIN_MAX", 1.0), ("MOT_SPIN_MIN", 0.0), ("MOT_SPIN_ARM", 0.0), ("FS_EKF_THRESH", 1.0)])
def test_listed_option_written_with_a_decimal_point(name, value):
    assert str(float(value)) in v.metadata("4.6")[name]["v"]
    assert v.validate(name, value, "4.6") == []


# ---------------------------------------------------------------- describe
def test_describe(small, monkeypatch):
    monkeypatch.setattr(v, "metadata", lambda version, vehicle="copter": {"P": {"h": "T", "d": "D", "u": "m", "rb": True, "v": {"0": "a"}, "b": {"1": "b"}}})
    assert v.describe("P", "4.7") == {"title": "T", "doc": "D", "units": "m", "reboot": True, "values": {"0": "a"}, "bitmask": {"1": "b"}}
    assert v.describe("Q", "4.7") == {"title": "", "doc": "", "units": "", "reboot": False, "values": None, "bitmask": None}


@pytest.mark.parametrize("version,name", [("4.7", "RTL_ALT_M"), ("4.6", "RTL_ALT")])
def test_describe_real_units(version, name):
    assert v.describe(name, version)["units"] == ("m" if version == "4.7" else "cm")
