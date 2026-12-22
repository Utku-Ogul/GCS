"""Shipped data: every part file, every template and the ArduPilot parameter lists. A typo here flies along in every build."""
import json
import math
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml

from app import catalog, quadplane, rules, versions

ROOT = Path(catalog.CATALOG_DIR)
VERSIONS = ["4.5", "4.6", "4.7"]
FILES = sorted(ROOT.rglob("*.yaml"))
CATS = {c["id"]: c for c in catalog.load_catalog()["categories"]}
RAW = [(d, p.stem, q) for d in ("parts", "research") for p in sorted((ROOT / d).glob("*.yaml")) if p.stem != "drone_types"
       for q in (yaml.safe_load(p.read_text(encoding="utf-8")).get("presets") or [])]
RESEARCH = [(c, q) for d, c, q in RAW if d == "research"]
TYPES = yaml.safe_load((ROOT / "research" / "drone_types.yaml").read_text(encoding="utf-8"))["presets"]
FIELDS = [(c, f) for c in CATS for f in CATS[c]["fields"]] + [("options", f) for f in catalog.load_catalog()["options"]]
field_id = lambda x: x if isinstance(x, str) else x["id"]          # noqa: E731


def field(cat, fid):
    return next((f for f in CATS[cat]["fields"] if f["id"] == fid), None)


# ---------------------------------------------------------------- YAML files
class Strict(yaml.SafeLoader):
    """YAML silently keeps the last of two equal keys; here it is an error."""


def _mapping(loader, node):
    keys = [loader.construct_object(k, deep=True) for k, _v in node.value]
    twice = [k for k, n in Counter(map(str, keys)).items() if n > 1]
    if twice:
        raise ValueError(f"{node.start_mark}: {twice} twice")
    return {k: loader.construct_object(v, deep=True) for k, (_k, v) in zip(keys, node.value)}


Strict.add_constructor("tag:yaml.org,2002:map", _mapping)


def test_the_strict_loader_finds_duplicates():
    with pytest.raises(ValueError, match="twice"):
        yaml.load("a: {kv: 1, kv: 2}", Strict)


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_no_key_twice(path):
    assert yaml.load(path.read_text(encoding="utf-8"), Strict)


def test_file_name_is_the_category_and_all_categories_are_ordered():
    for p in (ROOT / "parts").glob("*.yaml"):
        assert yaml.safe_load(p.read_text(encoding="utf-8"))["id"] == p.stem
    assert list(CATS) == catalog.ORDER
    for p in (ROOT / "research").glob("*.yaml"):
        assert p.stem in CATS or p.stem == "drone_types"            # any other name is ignored without a message


def test_only_these_parts_are_optional():
    assert {c for c in CATS if not CATS[c]["required"]} == {"vtol_frame", "gps", "rc_receiver", "telemetry", "companion", "rangefinder", "optical_flow"}


# ---------------------------------------------------------------- fields
@pytest.mark.parametrize("cat", CATS)
def test_field_ids_are_unique(cat):
    ids = [f["id"] for f in CATS[cat]["fields"]]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[a-z][a-z0-9_]*", i) for i in ids)


@pytest.mark.parametrize("cat,f", FIELDS, ids=field_id)
def test_field_definition(cat, f):
    assert f["type"] in {"number", "select", "bool", "bitmask", "port", "portmap", "text", "motors"} and f["label"]
    d = f.get("default")
    if f["type"] == "number":
        assert f["min"] < f["max"] and f["step"] > 0
        assert d is None or f["min"] <= d <= f["max"]
    if f["type"] == "select":
        vals = [o["value"] for o in f["options"]]
        assert len({str(v) for v in vals}) == len(vals) and all(o["label"] for o in f["options"]) and (d is None or d in vals)
    if f["type"] == "bitmask":
        bits = [b["bit"] for b in f["bits"]]
        assert len(bits) == len(set(bits)) and all(0 <= b < 32 for b in bits)
    if f["type"] == "bool":
        assert isinstance(d, bool)
    if f.get("required"):
        assert d is None                         # a required value with a default would never be asked for


@pytest.mark.parametrize("cat,f", [x for x in FIELDS if x[1].get("show_if")], ids=field_id)
def test_conditions_refer_to_possible_values(cat, f):
    """A typo in show_if hides a field (and its parameter) for ever."""
    others = {x["id"]: x for c, x in FIELDS if c == cat}
    for key, expected in f["show_if"].items():
        possible = [o["value"] for o in others[key]["options"]] if others[key]["type"] == "select" else [True, False]
        assert set(expected if isinstance(expected, list) else [expected]) <= set(possible)


def targets(cat, f, v):
    """(firmware, name in that version, canonical->version factor) for all vehicles and instances the field can be written to."""
    for vehicle in ("copter", "plane"):
        if (cat, vehicle) in (("frame", "plane"), ("vtol_frame", "copter")):
            continue
        for n in range(1, CATS[cat]["max_instances"] + 1):
            name = f["param"].format(n=n, b="" if n == 1 else n, s=1)
            if vehicle == "plane":
                name, _x = quadplane.plane_param(name, 1)
                if name is None:
                    continue
            name, factor = versions.to_version(name, 1.0, v)
            yield vehicle, name, factor * f.get("scale", 1)


BOUND = [(c, f) for c, f in FIELDS if f.get("param")]


@pytest.mark.parametrize("v", VERSIONS)
@pytest.mark.parametrize("cat,f", BOUND, ids=field_id)
def test_every_bound_parameter_exists(cat, f, v):
    found = list(targets(cat, f, v))
    assert found
    for vehicle, name, _k in found:
        assert name in versions.metadata(v, vehicle), (vehicle, v, name)


# Choices that ArduCopter knows but the documentation of an older version does not list
UNLISTED = {("BATT_FS_LOW_ACT", "4.5", 7), ("BATT_FS_CRT_ACT", "4.5", 7), ("BATT2_FS_LOW_ACT", "4.5", 7), ("BATT2_FS_CRT_ACT", "4.5", 7)}
# Sensors that a newer ArduPilot added; test_sensor_of_a_newer_firmware checks that the operator is told
NEWER = {"4.5": range(42, 49), "4.6": range(45, 49)}


@pytest.mark.parametrize("v,t", [(v, t) for v, types in NEWER.items() for t in types])
def test_sensor_of_a_newer_firmware(v, t):
    if str(t) in versions.metadata(v)["RNGFND1_TYPE"]["v"]:
        pytest.fail("known in this version: remove it from NEWER")
    assert [i["level"] for i in versions.validate("RNGFND1_TYPE", t, v)] == ["soft"]


@pytest.mark.parametrize("v", VERSIONS)
@pytest.mark.parametrize("cat,f", [x for x in BOUND if x[1]["type"] in ("select", "bitmask") and x[1]["id"] != "rate_ms"], ids=field_id)
def test_every_choice_is_defined_by_arducopter(cat, f, v):
    for vehicle, name, _k in targets(cat, f, v):
        meta = versions.metadata(v, vehicle)[name]
        if vehicle != "copter" and cat != "vtol_frame":
            continue                             # the numbers of ArduPlane differ: see test_unit_quadplane.py
        if f["type"] == "select" and "v" in meta:
            assert {str(o["value"]) for o in f["options"] if (name, v, o["value"]) not in UNLISTED
                    and not (name.startswith("RNGFND") and o["value"] in NEWER.get(v, ()))} <= set(meta["v"]), name
        if f["type"] == "bitmask" and "b" in meta:
            assert {str(b["bit"]) for b in f["bits"]} <= set(meta["b"]), name


@pytest.mark.parametrize("fid", ["fs_low_act", "fs_crt_act"])
def test_label_and_number_of_the_battery_actions_agree(fid):
    """The label must say what the number does in ArduCopter."""
    meta = versions.metadata("4.7")["BATT_FS_LOW_ACT"]["v"]
    for o in field("battery", fid)["options"]:
        words = {"None": "warn"}.get(o["label"], o["label"]).lower().replace(" / ", " ").replace("or", "").split()
        assert all(w in meta[str(o["value"])].lower() for w in words), (o, meta[str(o["value"])])


@pytest.mark.parametrize("cat,fid,name", [("rc_receiver", "fs_action", "FS_THR_ENABLE"), ("telemetry", "gcs_failsafe", "FS_GCS_ENABLE"), ("frame", "frame_type", "FRAME_TYPE")])
def test_other_safety_choices_agree_with_their_label(cat, fid, name):
    alias = {"else": "", "off": "disabled", "(not": "", "recommended)": "", "continue": "continue", "(legacy)": "", "(+)": "", "x": "x"}
    meta = versions.metadata("4.7")[name]["v"]
    for o in field(cat, fid)["options"]:
        have = meta[str(o["value"])].lower().replace(" ", "")
        for w in re.split(r"[ ,/]+", str(o["label"]).lower()):
            w = alias.get(w, w)
            if not (fid == "frame_type" and w in ("(reversed)",)):
                assert w in have, (o, have)


# ---------------------------------------------------------------- templates
def test_template_ids_are_unique():
    ids = Counter((c, q["id"]) for _d, c, q in RAW)
    assert [k for k, n in ids.items() if n > 1] == []


@pytest.mark.parametrize("cat,q", RESEARCH, ids=field_id)
def test_template_format(cat, q):
    assert re.fullmatch(r"[a-z0-9_.]+", q["id"]) and q["name"]
    assert q["sources"] and all(re.match(r"(https?://|libraries/)\S+$", s) for s in q["sources"])        # URL or ArduPilot file
    assert set(q) <= {"id", "name", "vendor", "specs", "values", "need_input", "sources", "notes", "verify"}
    assert isinstance(q.get("verify", False), bool)
    assert set(q.get("values") or {}) | set(q.get("need_input") or []) <= {f["id"] for f in CATS[cat]["fields"]}


@pytest.mark.parametrize("cat,q", [(c, q) for _d, c, q in RAW], ids=field_id)
def test_template_values_are_inside_the_field_limits(cat, q):
    for fid, value in (q.get("values") or {}).items():
        f = field(cat, fid)
        if f["type"] == "number":
            assert type(value) in (int, float) and f["min"] <= value <= f["max"], fid
        elif f["type"] == "select":
            assert value in [o["value"] for o in f["options"]], fid
        elif f["type"] == "bool":
            assert isinstance(value, bool), fid


@pytest.mark.parametrize("cat,q", RESEARCH, ids=field_id)
def test_missing_required_values_are_declared(cat, q):
    """Otherwise the user is not told that the data sheet does not give the value."""
    _values, missing = catalog.normalize(CATS[cat]["fields"], q.get("values"))
    labels = {f["label"] for f in CATS[cat]["fields"] if f["id"] in (q.get("need_input") or [])}
    assert set(missing) <= labels


@pytest.mark.parametrize("cat,q", [(c, q) for c, q in RESEARCH if q.get("need_input")], ids=field_id)
def test_a_value_is_not_known_and_unknown_at_once(cat, q):
    assert not [n for n in q["need_input"] if (q.get("values") or {}).get(n) is not None]


@pytest.mark.parametrize("q", [q for q in CATS["flight_controller"]["presets"]], ids=field_id)
def test_port_table_of_every_board(q):
    ports = catalog.parse_portmap(q["values"].get("ports") or field("flight_controller", "ports")["default"])
    assert ports and len(set(ports.values())) == len(ports)          # one SERIAL number, one connector


def test_physics_of_the_templates():
    """Digit and unit slips: poles are even, a rangefinder measures from near to far, an ESC pulse range is not reversed."""
    for _d, cat, q in RAW:
        v = q.get("values") or {}
        if v.get("poles"):
            assert v["poles"] % 2 == 0, q["id"]
        if cat == "rangefinder" and v.get("min_m") is not None and v.get("max_m") is not None:
            assert v["min_m"] < v["max_m"], q["id"]
        if v.get("pwm_min") and v.get("pwm_max"):
            assert 800 <= v["pwm_min"] < v["pwm_max"] <= 2200, q["id"]
        if v.get("cells_min") and v.get("cells_max"):
            assert v["cells_min"] <= v["cells_max"], q["id"]
        if cat == "propeller" and v.get("pitch_in"):
            assert v["pitch_in"] <= v["diameter_in"], q["id"]


@pytest.mark.parametrize("q", [q for _d, c, q in RAW if c == "rangefinder" and (q.get("values") or {}).get("max_m")], ids=field_id)
def test_range_fits_the_16_bit_centimetres_of_older_firmware(q):
    assert q["values"]["max_m"] * 100 <= 32767


# ---------------------------------------------------------------- drone types and example build
def apply_type(t) -> dict:
    comps = {"flight_controller": {"ports": "A=1,B=2,GPS1=3"}, "power_module": [{"monitor": 21}]}
    for cat, pid in t["apply"].items():
        comps[cat] = dict(catalog.preset(cat, pid)["values"], _preset=pid)
    comps["frame"] = {**comps.get("frame", {}), **(t.get("frame_values") or {})}
    return comps


@pytest.mark.parametrize("t", TYPES, ids=field_id)
def test_drone_type_refers_to_existing_templates(t):
    for cat, pid in t["apply"].items():
        assert catalog.preset(cat, pid), (cat, pid)
    for fid, value in (t.get("frame_values") or {}).items():
        assert value in [o["value"] for o in field("frame", fid)["options"]]
    for key, rng in (t.get("typical") or {}).items():
        if isinstance(rng, list):
            assert len(rng) == 2 and 0 < rng[0] <= rng[1], key
    assert t["sources"] and t["name"] and t["description"]


FULL = [t for t in TYPES if {"esc", "motor", "propeller", "battery"} <= set(t["apply"])]


@pytest.mark.parametrize("t", FULL, ids=field_id)
@pytest.mark.parametrize("v", VERSIONS)
def test_parts_of_a_drone_type_fit_together(t, v):
    r = rules.generate(apply_type(t), {"drone_type": t["id"]}, v)
    assert r["errors"] == [] and all(p["known"] for p in r["params"])
    assert [m for m in r["critical"] if "RC receiver" not in m] == []
    assert not [w for w in r["warnings"] if w.startswith("Drone type")]          # the recommendation must be inside its own usual range


def test_enough_drone_types_are_complete():
    assert len(FULL) >= 10


@pytest.mark.parametrize("v", VERSIONS)
def test_the_example_build_works(v):
    comps = {}
    for cat, ids in catalog.load_catalog()["starter"].items():
        comps[cat] = [dict(catalog.preset(cat, i)["values"], _preset=i) for i in (ids if isinstance(ids, list) else [ids])]
        assert len(comps[cat]) <= CATS[cat]["max_instances"]
    r = rules.generate(comps, {}, v)
    assert r["errors"] == [] and r["critical"] == [] and all(p["known"] for p in r["params"])


# ---------------------------------------------------------------- ArduPilot parameter lists
META = [(k, v) for k in ("copter", "plane") for v in VERSIONS]


@pytest.mark.parametrize("vehicle,v", META)
def test_parameter_list(vehicle, v):
    data = json.loads((versions.META_DIR / f"{vehicle}-{v}.json").read_text(encoding="utf-8"))
    assert data["source"].startswith(f"stable-{v}.") and len(data["params"]) > 4000
    for name, m in data["params"].items():
        assert re.fullmatch(r"[A-Z][A-Za-z0-9_]*", name), name
        assert len(name) <= 16 or name.startswith("SIM_"), name                 # the MAVLink param_id field has 16 characters
        assert set(m) <= {"h", "d", "r", "u", "v", "rb", "b"}, name
        if "r" in m:
            assert len(m["r"]) == 2 and all(math.isfinite(x) for x in m["r"]), name
            assert m["r"][0] <= m["r"][1] or name == "TA_GSP_AIRBRAKE", name     # -1..-10 in the ArduPilot documentation itself
        for k in m.get("v", {}):
            float(k)
        for k in m.get("b", {}):
            assert 0 <= int(k) < 64, name


@pytest.mark.parametrize("vehicle,v", META)
def test_the_list_belongs_to_the_firmware(vehicle, v):
    m = versions.metadata(v, vehicle)
    assert ("Q_ENABLE" in m) is (vehicle == "plane") and ("FRAME_CLASS" in m) is (vehicle == "copter")
    assert ("ATC_ACC_P_MAX" in m or "Q_A_ACC_P_MAX" in m) is (v == "4.7")
    assert ("GPS1_TYPE" in m) is (v != "4.5")


@pytest.mark.parametrize("vehicle,v", META)
@pytest.mark.parametrize("name,unit", [("BATT_LOW_VOLT", "V"), ("BATT_CRT_VOLT", "V"), ("BATT_CAPACITY", "mAh"), ("INS_GYRO_FILTER", "Hz"), ("FENCE_ALT_MAX", "m"),
                                       ("FENCE_RADIUS", "m")])
def test_units_the_rules_rely_on(vehicle, v, name, unit):
    assert versions.metadata(v, vehicle)[name]["u"] == unit
