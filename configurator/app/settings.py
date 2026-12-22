"""Server-side settings of the Security screen: every protection is a separate switch.

Stored outside the project (owner-readable only). A missing, damaged or partly invalid file gives the safe defaults.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import platform_files

DEFAULTS: dict[str, bool | int] = {
    "local_only": True,          # UDP/TCP listeners accept only this computer
    "source_lock": True,         # the first autopilot address is the only accepted sender
    "flood_guard": True,         # message budget, frequent telemetry is dropped first
    "operator_lock": True,       # one browser controls, everybody else is refused
    "observers": False,          # read-only door for other computers
    "max_observers": 2,
    "record_telemetry": True,    # .tlog of every connection
    "adsb": False,               # show traffic received by an ADS-B receiver on the vehicle
}
RANGES = {"max_observers": (1, 10)}
PROTECTIONS = ("local_only", "source_lock", "flood_guard", "operator_lock")      # turning one OFF needs confirmation


def valid(name: str, value) -> bool:
    if name not in DEFAULTS:
        return False
    if name in RANGES:
        lo, hi = RANGES[name]
        return type(value) is int and lo <= value <= hi
    return type(value) is bool


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            ok = isinstance(data, dict) and all(valid(k, v) for k, v in data.items() if k in DEFAULTS)
        except (OSError, ValueError, RecursionError):      # RecursionError: absurdly nested JSON
            data, ok = {}, False
        # all or nothing: a damaged file must not leave a half permissive configuration
        self._values = {**DEFAULTS, **({k: v for k, v in data.items() if k in DEFAULTS} if ok else {})}

    @staticmethod
    def default(name: str):
        return DEFAULTS[name]

    def get(self, name: str):
        return self._values[name]

    def all(self) -> dict:
        return dict(self._values)

    def force(self, **changes) -> None:
        """Without checks or saving (tests)."""
        self._values = {**self._values, **changes}

    def update(self, changes: dict) -> None:
        """Checks everything, saves, then applies: all changes or none. ValueError / OSError if not possible."""
        bad = [k for k, v in changes.items() if not valid(k, v)]
        if bad or not changes:
            raise ValueError(", ".join(map(str, bad)))
        with self._lock:
            new = {**self._values, **changes}
            platform_files.write_private(self.path, json.dumps(new, indent=1))
            self._values = new


SETTINGS = Settings(Path(os.environ.get("GCS_SETTINGS_FILE") or platform_files.CONFIG_DIR / "settings.json"))
