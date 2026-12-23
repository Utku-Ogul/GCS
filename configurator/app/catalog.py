"""Part catalog (v2): field schemas in catalog/parts/*.yaml + templates in catalog/research/*.yaml (checked by hand)
and catalog/extended/*.yaml (large lists from product listings, ArduPilot board definitions and documentation).

In a build every category holds an *instance list* (e.g. 2 GPS units, 2 batteries):
    components = {"gps": [{...fields..., "_overrides": "GPS_SAVE_CFG=0"}, {...}], ...}
A plain dict is also accepted for single-instance categories.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .i18n import _, catalog_text

CATALOG_DIR = Path(__file__).resolve().parent.parent / "catalog"

# Order of the categories in the user interface
ORDER = ["frame", "vtol_frame", "flight_controller", "esc", "motor", "propeller", "battery", "power_module",
         "gps", "rc_receiver", "telemetry", "companion", "rangefinder", "optical_flow"]


_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _load_yaml(path: Path):
    with open(path, encoding="utf-8") as f:
        return yaml.load(f, Loader=_Loader) or {}      # nosec B506 - the safe loader, in C where available


@lru_cache(maxsize=1)
def load_catalog() -> dict:
    cats = {}
    for p in sorted((CATALOG_DIR / "parts").glob("*.yaml")):
        c = _load_yaml(p)
        c["presets"] = c.get("presets") or []
        c.setdefault("max_instances", 1)
        cats[c["id"]] = c
    # Add the templates. Research data wins over parts/, an extended entry never replaces a checked one.
    for p in [*sorted((CATALOG_DIR / "research").glob("*.yaml")), *sorted((CATALOG_DIR / "extended").glob("*.yaml"))]:
        extended = p.parent.name == "extended"
        cat = cats.get(p.stem)
        if not cat:
            continue
        fields = {f["id"] for f in cat["fields"]}
        by_id = {x["id"]: x for x in cat["presets"]}
        for preset in _load_yaml(p).get("presets") or []:
            if extended:
                if preset["id"] in by_id:
                    continue
                preset["extended"] = True
            values = preset.get("values") or {}
            preset["values"] = {k: v for k, v in values.items() if k in fields}
            preset["dropped"] = sorted(set(values) - fields)
            preset["need_input"] = [f for f in preset.get("need_input") or [] if f in fields]
            by_id[preset["id"]] = preset
        cat["presets"] = list(by_id.values())
    ordered = [cats[c] for c in ORDER if c in cats] + [c for k, c in cats.items() if k not in ORDER]
    return {
        "categories": ordered,
        "options": _load_yaml(CATALOG_DIR / "options.yaml")["options"],
        "starter": _load_yaml(CATALOG_DIR / "starter.yaml") if (CATALOG_DIR / "starter.yaml").exists() else {},
        "drone_types": _drone_types(cats),
    }


def _drone_types(cats: dict) -> list[dict]:
    """research/drone_types.yaml: drone classes (5" FPV, 10" development, heavy lift ...).
    Template ids in apply that do not exist are dropped."""
    path = CATALOG_DIR / "research" / "drone_types.yaml"
    if not path.exists():
        return []
    out = []
    for t in _load_yaml(path).get("presets") or []:
        apply = {}
        for cat_id, pid in (t.get("apply") or {}).items():
            cat = cats.get(cat_id)
            if cat and any(x["id"] == pid for x in cat["presets"]):
                apply[cat_id] = pid
        t["apply"] = apply
        out.append(t)
    return out


def drone_type(type_id: str | None) -> dict | None:
    if not type_id:
        return None
    return next((t for t in load_catalog()["drone_types"] if t["id"] == type_id), None)


def category(cat_id: str) -> dict:
    for c in load_catalog()["categories"]:
        if c["id"] == cat_id:
            return c
    raise KeyError(cat_id)


@lru_cache(maxsize=1)
def _preset_index() -> dict[tuple[str, str], dict]:
    return {(c["id"], p["id"]): p for c in load_catalog()["categories"] for p in c["presets"]}


def preset(cat_id: str, preset_id: str) -> dict | None:
    return _preset_index().get((cat_id, preset_id)) if isinstance(preset_id, str) else None


# --------------------------------------------------------------------------- normalize
def _visible(field: dict, values: dict) -> bool:
    cond = field.get("show_if")
    if not cond:
        return True
    for key, expected in cond.items():
        allowed = expected if isinstance(expected, list) else [expected]
        if str(values.get(key)) not in {str(a) for a in allowed}:
            return False
    return True


def _coerce(field: dict, value: Any) -> Any:
    t = field["type"]
    if value is None or value == "":
        return field.get("default")
    if t == "number":
        return float(value)
    if t == "bool":
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes", "on")
        return bool(value)
    if t == "bitmask":
        if isinstance(value, list):
            mask = 0
            for b in value:
                if not 0 <= int(b) <= 31:
                    raise ValueError(_("invalid option for '{field}': {v}", field=catalog_text(field["label"]), v=b))
                mask |= 1 << int(b)              # a bit given twice is still the same bit
            return mask
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(_("invalid option for '{field}': {v}", field=catalog_text(field["label"]), v=value))
        return int(value)
    if t == "select":
        for opt in field["options"]:
            if str(opt["value"]) == str(value):
                return opt["value"]
        raise ValueError(_("invalid option for '{field}': {v}", field=catalog_text(field["label"]), v=value))
    if t == "motors":
        if not isinstance(value, list) or not all(isinstance(m, dict) for m in value):
            raise ValueError(_("invalid option for '{field}': {v}", field=catalog_text(field["label"]), v=str(value)[:40]))
        return [_coerce_motor(m) for m in value]
    return str(value).strip()


def _coerce_motor(m: dict) -> dict:
    d = str(m.get("dir", "ccw")).lower()
    if d not in ("cw", "ccw"):
        raise ValueError(_("Motor direction must be cw/ccw: {d}", d=d))
    dist = m.get("dist")
    row = {"angle": float(m.get("angle", 0)), "dist": 1.0 if dist in (None, "") else float(dist), "dir": d,     # 0 = in the centre
           "throttle": float(m.get("throttle", 1) or 1)}
    if not all(math.isfinite(row[k]) for k in ("angle", "dist", "throttle")) or row["dist"] < 0:
        raise ValueError(_("Motor table: angle, distance and throttle must be numbers, the distance not negative"))
    return row


def _check_number(field: dict, value: float) -> None:
    """The limits of the schema: the browser shows them, but a saved or imported build can hold anything."""
    label = catalog_text(field["label"])
    lo, hi = field.get("min", -math.inf), field.get("max", math.inf)
    if not (math.isfinite(value) and lo <= value <= hi):
        raise ValueError(_("'{field}' must be between {lo:g} and {hi:g}, not {v:g}", field=label, lo=lo, hi=hi, v=value))
    if field.get("whole") and not value.is_integer():
        raise ValueError(_("'{field}' must be a whole number, not {v:g}", field=label, v=value))


def normalize(fields: list[dict], raw: dict | None) -> tuple[dict, list[str]]:
    """-> (values of the visible fields, labels of the missing required fields)"""
    raw = raw or {}
    values = {f["id"]: _coerce(f, raw.get(f["id"])) for f in fields}
    visible = {f["id"]: values[f["id"]] for f in fields if _visible(f, values)}
    for f in fields:
        if f["type"] == "number" and visible.get(f["id"]) is not None:
            _check_number(f, float(visible[f["id"]]))
    missing = [catalog_text(f["label"]) for f in fields
               if f.get("required") and f["id"] in visible and visible[f["id"]] is None]
    return visible, missing


def visible_fields(cat_id: str, values: dict) -> list[dict]:
    return [f for f in category(cat_id)["fields"] if f["id"] in values]


def normalize_options(raw: dict | None) -> dict:
    return normalize(load_catalog()["options"], raw)[0]


def instances(raw) -> list[dict]:
    """Turns a category entry into an instance list."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [raw]
    return [x for x in raw if x]


def parse_portmap(text: str) -> dict[str, int]:
    """'TELEM1=1, GPS1=3' -> {'TELEM1': 1, 'GPS1': 3}"""
    ports: dict[str, int] = {}
    for part in (text or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        label, sep, num = part.partition("=")
        if not sep:
            raise ValueError(_("Invalid port definition: '{part}' (expected LABEL=number)", part=part))
        n = int(num.strip())
        if n == 0:          # SERIAL0 = USB; no device can be assigned, skip silently
            continue
        if not 1 <= n <= 9:
            raise ValueError(_("The SERIAL number must be 1-9: '{part}'", part=part))
        ports[label.strip().upper()] = n
    return ports


def parse_overrides(text: str) -> tuple[dict[str, float], list[str]]:
    """'GPS_SAVE_CFG=0\\nSERIAL3_OPTIONS = 4' -> ({...}, errors)"""
    out, errors = {}, []
    for raw in (text or "").replace(",", "\n").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, sep, val = line.partition("=")
        name = name.strip().upper()
        try:
            if not sep or not name:
                raise ValueError
            value = float(val.strip())
            if not math.isfinite(value):
                raise ValueError
            out[name] = value
        except ValueError:
            errors.append(_("Custom parameter line not understood: '{line}' (expected NAME=value)", line=line))
    return out, errors


def parse_motor_list(text: str) -> list[int]:
    """'2,4' or '2 4' -> [2, 4]. Anything else is an error: a dropped entry would leave a motor with the wrong direction."""
    parts = str(text or "").replace(",", " ").split()
    for x in parts:
        if not (x.isascii() and x.isdigit() and len(x) <= 3):
            raise ValueError(_("Invalid motor list: '{part}' (expected numbers such as 2,4)", part=x))
    return [int(x) for x in parts]
