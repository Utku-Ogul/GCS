"""Translates parameter names/units for a firmware version and validates against the official metadata.

The rule engine always produces parameters with their *canonical* (newest, 4.7) names.
Here they are translated to the target version and compared with ArduPilot's official list for that version.
"""
from __future__ import annotations

import json
from functools import lru_cache
import re
from pathlib import Path

from .i18n import _

META_DIR = Path(__file__).resolve().parent.parent / "data" / "metadata"
DEFAULT_VERSION = "4.7"
FIRMWARE = {"copter": "ArduCopter", "plane": "ArduPlane"}

# (canonical name, old name, the old name is used BEFORE this version, canonical->old factor)
RENAMES: list[tuple[str, str, str, float]] = [
    ("ATC_ACC_P_MAX", "ATC_ACCEL_P_MAX", "4.7", 100.0),   # deg/s/s -> cdeg/s/s
    ("ATC_ACC_R_MAX", "ATC_ACCEL_R_MAX", "4.7", 100.0),
    ("ATC_ACC_Y_MAX", "ATC_ACCEL_Y_MAX", "4.7", 100.0),
    ("Q_A_ACC_P_MAX", "Q_A_ACCEL_P_MAX", "4.7", 100.0),   # the same change on QuadPlanes
    ("Q_A_ACC_R_MAX", "Q_A_ACCEL_R_MAX", "4.7", 100.0),
    ("Q_A_ACC_Y_MAX", "Q_A_ACCEL_Y_MAX", "4.7", 100.0),
    ("Q_WP_SPD", "Q_WP_SPEED", "4.7", 100.0),
    ("MAV_GCS_SYSID", "SYSID_MYGCS", "4.7", 1.0),         # 4.7: SYSID_MYGCS -> MAV_GCS_SYSID
    ("MAV_SYSID", "SYSID_THISMAV", "4.7", 1.0),
    ("RTL_ALT_M", "RTL_ALT", "4.7", 100.0),                 # m -> cm
    ("RTL_ALT_FINAL_M", "RTL_ALT_FINAL", "4.7", 100.0),
    ("WP_SPD", "WPNAV_SPEED", "4.7", 100.0),                # m/s -> cm/s
]
# 4.7: SRn_<group> stream rates became MAV(n+1)_<group> (the index shifts by one)
for _n in range(7):
    for _g in ("RAW_SENS", "EXT_STAT", "RC_CHAN", "RAW_CTRL", "POSITION", "EXTRA1", "EXTRA2", "EXTRA3", "PARAMS", "ADSB"):
        RENAMES.append((f"MAV{_n + 1}_{_g}", f"SR{_n}_{_g}", "4.7", 1.0))
for _n in (1, 2):
    _s = "" if _n == 1 else "2"
    RENAMES += [
        # 4.6: the GPS parameters moved under the GPSn_ prefix
        (f"GPS{_n}_TYPE", f"GPS_TYPE{_s}", "4.6", 1.0),
        (f"GPS{_n}_RATE_MS", f"GPS_RATE_MS{_s}", "4.6", 1.0),
        (f"GPS{_n}_GNSS_MODE", f"GPS_GNSS_MODE{_s}", "4.6", 1.0),
        (f"GPS{_n}_DELAY_MS", f"GPS_DELAY_MS{_s}", "4.6", 1.0),
        (f"GPS{_n}_COM_PORT", f"GPS_COM_PORT{_s}", "4.6", 1.0),
        (f"GPS{_n}_CAN_NODEID", f"GPS_CAN_NODEID{_n}", "4.6", 1.0),
        (f"GPS{_n}_POS_X", f"GPS_POS{_n}_X", "4.6", 1.0),
        (f"GPS{_n}_POS_Y", f"GPS_POS{_n}_Y", "4.6", 1.0),
        (f"GPS{_n}_POS_Z", f"GPS_POS{_n}_Z", "4.6", 1.0),
        (f"GPS{_n}_MB_TYPE", f"GPS_MB{_n}_TYPE", "4.6", 1.0),
        (f"GPS{_n}_MB_OFS_X", f"GPS_MB{_n}_OFS_X", "4.6", 1.0),
        (f"GPS{_n}_MB_OFS_Y", f"GPS_MB{_n}_OFS_Y", "4.6", 1.0),
        (f"GPS{_n}_MB_OFS_Z", f"GPS_MB{_n}_OFS_Z", "4.6", 1.0),
        # 4.7: distance sensor cm -> m
        (f"RNGFND{_n}_MIN", f"RNGFND{_n}_MIN_CM", "4.7", 100.0),
        (f"RNGFND{_n}_MAX", f"RNGFND{_n}_MAX_CM", "4.7", 100.0),
        (f"RNGFND{_n}_GNDCLR", f"RNGFND{_n}_GNDCLEAR", "4.7", 100.0),
    ]


_VER_RE = re.compile(r"^\s*v?(\d{1,2})\.(\d{1,2})")


def _vt(v: str) -> tuple[int, ...]:
    m = _VER_RE.match(str(v))
    if not m:
        raise ValueError(_("Invalid firmware version: {v!r} (e.g. 4.6 or 4.7.3)", v=str(v)[:20]))
    return int(m.group(1)), int(m.group(2))


def known(v: str) -> bool:
    """Does it look like a version? What the vehicle sends can be damaged."""
    return bool(_VER_RE.match(v))


def available_versions() -> list[str]:
    return sorted((p.stem.split("-", 1)[1] for p in META_DIR.glob("copter-*.json")), key=_vt)


def closest_version(v: str | None) -> str:
    """Maps a version from the vehicle such as '4.7.3' to the closest metadata we have."""
    avail = available_versions()
    if not v:
        return DEFAULT_VERSION if DEFAULT_VERSION in avail else avail[-1]
    want = _vt(v)
    older = [a for a in avail if _vt(a) <= want]
    return older[-1] if older else avail[0]


@lru_cache(maxsize=8)
def metadata(version: str, vehicle: str = "copter") -> dict:
    """vehicle: copter or plane"""
    path = META_DIR / f"{'plane' if vehicle == 'plane' else 'copter'}-{version}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["params"]


def to_version(name: str, value: float, version: str) -> tuple[str, float]:
    """Translates name and unit to the target version. Both ways: a new name to an old version, an old name (custom
    user parameter, e.g. RTL_ALT cm) to the new version (RTL_ALT_M m)."""
    for canon, old, before, factor in RENAMES:
        if name == canon and _vt(version) < _vt(before):
            return old, value * factor
        if name == old and _vt(version) >= _vt(before):
            return canon, value / factor
    return name, value


def validate(name: str, value: float, version: str, vehicle: str = "copter") -> list[dict]:
    """Does the parameter exist in this version and is the value sensible?

    level="error": the parameter does not exist in this version (cannot be written / wrong name).
    level="soft" : outside the recommended range/options in the metadata. The ranges in the ArduPilot
                   documentation are advisory (e.g. ATC_RAT_YAW_FLTE defaults to 2.5
                   while the documented range is 5-50), so this does not block writing.
    """
    meta = metadata(version, vehicle).get(name)
    if meta is None:
        return [{"level": "error", "msg": _("{name} is not in the {firmware} {version} parameter list", name=name, version=version, firmware=FIRMWARE[vehicle])}]
    issues = []
    if "r" in meta:
        lo, hi = meta["r"]
        if not lo <= value <= hi:
            issues.append({"level": "soft", "msg": _("outside the recommended range [{lo:g}, {hi:g}]", lo=lo, hi=hi)})
    elif "v" in meta and float(value).is_integer() and float(value) not in map(float, meta["v"]):     # codes like "1.0"
        issues.append({"level": "soft", "msg": _("not one of the listed options")})
    if "b" in meta and float(value).is_integer():
        allowed = sum(1 << int(b) for b in meta["b"])
        if int(value) & ~allowed:
            issues.append({"level": "soft", "msg": _("contains undefined bits")})
    return issues


def describe(name: str, version: str, vehicle: str = "copter") -> dict:
    meta = metadata(version, vehicle).get(name) or {}
    return {
        "title": meta.get("h", ""),
        "doc": meta.get("d", ""),
        "units": meta.get("u", ""),
        "reboot": bool(meta.get("rb")),
        "values": meta.get("v"),
        "bitmask": meta.get("b"),
    }
