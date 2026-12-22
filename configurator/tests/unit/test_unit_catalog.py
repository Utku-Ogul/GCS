"""app/catalog.py: reading user input (normalize, port tables, custom parameters) and loading the part files."""
import copy

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import catalog
from app.i18n import LANG


def coerce(kind, value, **kw):
    return catalog._coerce({"id": "x", "label": "X", "type": kind, "default": "DEF", **kw}, value)


# ---------------------------------------------------------------- values of a field
@pytest.mark.parametrize("kind", ["number", "bool", "bitmask", "select", "text", "port", "motors"])
@pytest.mark.parametrize("empty", [None, ""])
def test_empty_means_default(kind, empty):
    assert coerce(kind, empty) == "DEF"


@pytest.mark.parametrize("value,expected", [(0, 0.0), ("0", 0.0), ("4", 4.0), (" 4.5 ", 4.5), (-1, -1.0), ("1e3", 1000.0), (True, 1.0)])
def test_number(value, expected):
    got = coerce("number", value)
    assert got == expected and type(got) is float


@pytest.mark.parametrize("bad", ["abc", "4,5", "4S", [1], {}, object()])
def test_number_that_cannot_be_read(bad):
    with pytest.raises((ValueError, TypeError)):
        coerce("number", bad)


@pytest.mark.parametrize("value,expected", [(True, True), (False, False), (1, True), (0, False), ("true", True), ("TRUE", True), ("on", True), ("yes", True),
                                            ("1", True), ("false", False), ("False", False), ("0", False), ("off", False), ("no", False)])
def test_bool(value, expected):
    """bool('false') is True in Python: a failsafe or fence switched off as text would be on, and the other way round."""
    assert coerce("bool", value) is expected


@pytest.mark.parametrize("value,expected", [([], 0), ([0], 1), ([0, 3], 9), (["1", "2"], 6), (5, 5), ("5", 5), ("5.0", 5), (0, 0), ([31], 1 << 31)])
def test_bitmask(value, expected):
    assert coerce("bitmask", value) == expected


@pytest.mark.parametrize("bits,expected", [([0, 0], 1), ([1, 3, 1], 10)])
def test_bitmask_with_a_repeated_bit(bits, expected):
    assert coerce("bitmask", bits) == expected


OPTIONS = {"options": [{"value": 1, "label": "a"}, {"value": 0, "label": "b"}, {"value": "x", "label": "c"}, {"value": -1, "label": "d"}]}


@pytest.mark.parametrize("value,expected", [(1, 1), ("1", 1), (0, 0), ("0", 0), ("x", "x"), (-1, -1), ("-1", -1)])
def test_select_returns_the_value_of_the_schema(value, expected):
    got = coerce("select", value, **OPTIONS)
    assert got == expected and type(got) is type(expected)


@pytest.mark.parametrize("bad", [2, "X", "a", "1 ", [1], {"value": 1}])
def test_select_refuses_everything_else(bad):
    with pytest.raises(ValueError, match="invalid option for 'X'"):
        coerce("select", bad, **OPTIONS)


@pytest.mark.parametrize("value,expected", [(" TELEM1 ", "TELEM1"), (5, "5"), ("   ", "")])
def test_text_is_trimmed(value, expected):
    assert coerce("text", value) == expected


@pytest.mark.parametrize("raw,expected", [
    ({}, {"angle": 0, "dist": 1, "dir": "ccw", "throttle": 1}), ({"dir": "CW", "angle": "90"}, {"angle": 90, "dist": 1, "dir": "cw", "throttle": 1}),
    ({"dist": None, "throttle": None}, {"angle": 0, "dist": 1, "dir": "ccw", "throttle": 1}),
    ({"dist": .5, "throttle": .7, "angle": -45, "extra": 1}, {"angle": -45, "dist": .5, "dir": "ccw", "throttle": .7})])
def test_motor_row(raw, expected):
    assert coerce("motors", [raw]) == [expected]


@pytest.mark.parametrize("bad", [{"dir": "clockwise"}, {"dir": None}, {"dir": ""}])
def test_motor_direction_is_never_guessed(bad):
    with pytest.raises(ValueError, match="cw/ccw"):
        coerce("motors", [bad])


# ---------------------------------------------------------------- normalize and visibility
FIELDS = [{"id": "kind", "label": "Kind", "type": "select", "default": 1, "options": [{"value": 1, "label": "1"}, {"value": 2, "label": "2"}]},
          {"id": "a", "label": "A", "type": "number", "default": None, "required": True, "show_if": {"kind": 1}},
          {"id": "b", "label": "B", "type": "number", "default": 7, "show_if": {"kind": [2, 3]}},
          {"id": "on", "label": "On", "type": "bool", "default": False},
          {"id": "c", "label": "C", "type": "number", "default": 3, "show_if": {"on": True, "kind": 1}}]


@pytest.mark.parametrize("raw,values,missing", [
    (None, {"kind": 1, "a": None, "on": False}, ["A"]), ({}, {"kind": 1, "a": None, "on": False}, ["A"]), ({"a": 0}, {"kind": 1, "a": 0, "on": False}, []),
    ({"kind": 2}, {"kind": 2, "b": 7, "on": False}, []), ({"kind": "2", "a": 5, "b": 1}, {"kind": 2, "b": 1, "on": False}, []),
    ({"a": 1, "on": "true"}, {"kind": 1, "a": 1, "on": True, "c": 3}, []), ({"kind": 2, "on": True}, {"kind": 2, "b": 7, "on": True}, [])])
def test_normalize(raw, values, missing):
    assert catalog.normalize(FIELDS, raw) == (values, missing)


def test_normalize_does_not_change_its_input():
    raw = {"a": "1", "zzz": 5}
    before = copy.deepcopy((FIELDS, raw))
    catalog.normalize(FIELDS, raw)
    assert (FIELDS, raw) == before


def test_visible_fields_follow_the_values():
    shown = [f["id"] for f in catalog.visible_fields("esc", {"protocol": "pwm", "pwm_min": 0})]
    assert shown == ["protocol", "pwm_min"]


def test_normalize_options():
    o = catalog.normalize_options(None)
    assert o == {"initial_tune": True, "failsafes": True, "fence": True, "fence_alt_max": 120, "fence_radius": 150, "nav_source": "gps", "gps_auto_switch": 1}
    assert "fence_radius" not in catalog.normalize_options({"fence": False})


LIMITED = [{"id": "n", "label": "Count", "type": "number", "default": None, "min": 1, "max": 24, "whole": True, "show_if": {"on": True}},
           {"id": "x", "label": "X", "type": "number", "default": None, "min": -1, "max": 1.5}, {"id": "on", "label": "On", "type": "bool", "default": True}]


@pytest.mark.parametrize("raw,ok", [({"n": 1}, True), ({"n": 24}, True), ({"n": 0}, False), ({"n": 25}, False), ({"n": 4.7}, False), ({"n": "nan"}, False),
                                    ({"x": -1}, True), ({"x": 1.5}, True), ({"x": 1.51}, False), ({"x": -1.01}, False), ({"x": "inf"}, False), ({"n": None}, True)])
def test_limits_of_number_fields(raw, ok):
    if ok:
        assert catalog.normalize(LIMITED, raw)[0].items() >= raw.items()
    else:
        with pytest.raises(ValueError, match="'Count'" if "n" in raw else "'X'"):
            catalog.normalize(LIMITED, raw)


def test_a_hidden_field_with_an_old_value_does_not_block():
    assert catalog.normalize(LIMITED, {"on": False, "n": 99}) == ({"x": None, "on": False}, [])


@pytest.mark.parametrize("bad", [[-1], [32], [10**9], "nan", "inf"])
def test_impossible_bitmask(bad):
    with pytest.raises(ValueError):
        coerce("bitmask", bad)


@pytest.mark.parametrize("bad", [{"angle": "nan"}, {"dist": "inf"}, {"dist": -1}, {"throttle": "nan"}])
def test_motor_row_must_have_real_numbers(bad):
    with pytest.raises(ValueError, match="Motor table"):
        coerce("motors", [bad])


# ---------------------------------------------------------------- small helpers
@pytest.mark.parametrize("raw,n", [(None, 0), ([], 0), ({}, 1), ({"a": 1}, 1), ([{"a": 1}, None, {"b": 1}], 2)])
def test_instances(raw, n):
    assert len(catalog.instances(raw)) == n


@pytest.mark.parametrize("text,expected", [
    ("TELEM1=1, GPS1=3", {"TELEM1": 1, "GPS1": 3}), ("telem1=1;gps1=3", {"TELEM1": 1, "GPS1": 3}), (" A = 9 ,", {"A": 9}), ("", {}), (None, {}), (" , ;", {}),
    ("USB=0, A=1", {"A": 1}), ("A=1, A=2", {"A": 2})])
def test_portmap(text, expected):
    assert catalog.parse_portmap(text) == expected


@pytest.mark.parametrize("text", ["TELEM1", "TELEM1:1", "A=", "A=x", "A=10", "A=-1", "A=1.5", "A=1=2"])
def test_bad_portmap(text):
    with pytest.raises(ValueError):
        catalog.parse_portmap(text)


@pytest.mark.parametrize("text,expected", [
    ("GPS_SAVE_CFG=0\nSERIAL3_OPTIONS = 4", {"GPS_SAVE_CFG": 0, "SERIAL3_OPTIONS": 4}), ("a=1, b=2", {"A": 1, "B": 2}), ("A=1\r\nB=-2.5e1", {"A": 1, "B": -25}),
    ("# only a comment\n\nA=1 # why", {"A": 1}), ("A=1\nA=2", {"A": 2}), ("", {}), (None, {})])
def test_overrides(text, expected):
    assert catalog.parse_overrides(text) == (expected, [])


def test_good_lines_are_kept_and_every_bad_one_is_reported():
    out, errors = catalog.parse_overrides("A=1\nB\n=3\nC=x\nD=4")
    assert out == {"A": 1, "D": 4} and len(errors) == 3 and "'B'" in errors[0] and "'C=x'" in errors[2]


def test_decimal_comma_in_a_custom_parameter_is_reported():
    assert catalog.parse_overrides("BATT_LOW_VOLT=14,4")[1]


@pytest.mark.parametrize("text,expected", [("2,4", [2, 4]), ("2 4", [2, 4]), (" 2 ,, 4 ", [2, 4]), ("", []), (None, []), (3, [3]), ("10,11", [10, 11])])
def test_motor_list(text, expected):
    assert catalog.parse_motor_list(text) == expected


@pytest.mark.parametrize("text", ["\u00b2,3", "1-4", "M2", "2;4", "-1", "1.5", "9" * 5000])
def test_unreadable_motor_list_is_an_error_and_nothing_is_dropped(text):
    with pytest.raises(ValueError, match="Invalid motor list"):
        catalog.parse_motor_list(text)


@given(st.text(max_size=40))
@settings(max_examples=200, deadline=None)
def test_text_parsers_only_raise_value_errors(text):
    out, errors = catalog.parse_overrides(text)
    assert all(isinstance(v, float) and k == k.strip().upper() and k for k, v in out.items()) and all(isinstance(e, str) for e in errors)
    try:
        ports = catalog.parse_portmap(text)
    except ValueError:
        return
    assert all(1 <= n <= 9 for n in ports.values())


# ---------------------------------------------------------------- loading
@pytest.fixture
def files(tmp_path, monkeypatch):
    """A small catalog of its own; the cache of the real one is not kept."""
    for d in ("parts", "research"):
        (tmp_path / d).mkdir()
    (tmp_path / "options.yaml").write_text("options: []\n", encoding="utf-8")
    monkeypatch.setattr(catalog, "CATALOG_DIR", tmp_path)
    catalog.load_catalog.cache_clear()
    yield tmp_path
    catalog.load_catalog.cache_clear()


PART = "id: {id}\ntitle: {id}\nrequired: false\nfields:\n  - {{id: kv, label: KV, type: number, default: null}}\npresets:\n{presets}"


def test_research_data_is_merged(files):
    (files / "parts" / "motor.yaml").write_text(PART.format(id="motor", presets="  - {id: a, name: old, values: {kv: 1}}\n  - {id: b, name: B, values: {kv: 2}}\n"), encoding="utf-8")
    (files / "research" / "motor.yaml").write_text("presets:\n  - {id: a, name: new, values: {kv: 5, colour: 1}, need_input: [kv, size]}\n  - {id: c, name: C}\n", encoding="utf-8")
    (files / "research" / "unknown.yaml").write_text("presets: [{id: z}]\n", encoding="utf-8")
    cat = catalog.load_catalog()
    assert [c["id"] for c in cat["categories"]] == ["motor"] and cat["starter"] == {} and cat["drone_types"] == []
    a, b, c = cat["categories"][0]["presets"]
    assert (a["name"], a["values"], a["dropped"], a["need_input"]) == ("new", {"kv": 5}, ["colour"], ["kv"])
    assert b["values"] == {"kv": 2} and c["values"] == {} and c["need_input"] == []
    assert cat["categories"][0]["max_instances"] == 1


def test_order_and_unknown_categories(files):
    for c in ("zzz", "motor", "frame"):
        (files / "parts" / f"{c}.yaml").write_text(PART.format(id=c, presets=""), encoding="utf-8")
    assert [c["id"] for c in catalog.load_catalog()["categories"]] == ["frame", "motor", "zzz"]


def test_drone_type_drops_templates_that_do_not_exist(files):
    (files / "parts" / "motor.yaml").write_text(PART.format(id="motor", presets="  - {id: a, name: A, values: {kv: 1}}\n"), encoding="utf-8")
    (files / "research" / "drone_types.yaml").write_text("presets:\n  - {id: t, name: T, apply: {motor: a, esc: q}}\n  - {id: u, name: U, apply: {motor: gone}}\n  - {id: w}\n", encoding="utf-8")
    assert [t["apply"] for t in catalog.load_catalog()["drone_types"]] == [{"motor": "a"}, {}, {}]


def test_lookup():
    assert catalog.category("esc")["id"] == "esc" and catalog.preset("esc", "generic_pwm")["values"] == {"protocol": "pwm"}
    assert catalog.preset("esc", "nope") is None and catalog.drone_type(None) is None and catalog.drone_type("nope") is None
    assert catalog.drone_type("fpv_5in")["id"] == "fpv_5in"
    with pytest.raises(KeyError):
        catalog.category("nope")


def test_the_catalog_is_not_changed_by_generating():
    from test_unit_rules_builder import gen
    before = copy.deepcopy(catalog.load_catalog())
    gen(vtol_frame={}, telemetry=[{"port": "TELEM1", "ser_options": [1]}])
    gen({"drone_type": "fpv_5in"}, frame={"frame_class": 15})
    assert catalog.load_catalog() == before


def test_error_text_uses_the_language_of_the_request():
    f = next(x for x in catalog.category("esc")["fields"] if x["id"] == "protocol")
    token = LANG.set("tr")
    try:
        with pytest.raises(ValueError) as e:
            catalog._coerce(f, "??")
    finally:
        LANG.reset(token)
    assert "invalid option" not in str(e.value) and "??" in str(e.value)
