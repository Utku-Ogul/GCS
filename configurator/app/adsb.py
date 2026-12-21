"""Nearby air traffic from an ADS-B receiver on the vehicle (ADSB_VEHICLE). Optional and off by default.

It only informs. Nothing here ever moves the vehicle, and an empty list never means that the sky is empty: many aircraft do not
transmit. Units and validity flags: https://mavlink.io/en/messages/common.html#ADSB_VEHICLE
"""
from __future__ import annotations

import math
import threading
import time

from .settings import SETTINGS

STALE_S, REMOVE_S, MAX_AIRCRAFT = 10.0, 30.0, 200
WARN_M, CRITICAL_M, VERTICAL_M, HYSTERESIS = 2000.0, 500.0, 300.0, 1.1
COORDS, ALTITUDE, HEADING, VELOCITY, CALLSIGN, SQUAWK, SIMULATED, VERTICAL = 1, 2, 4, 8, 16, 32, 64, 128


def distance(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(a)))


class Traffic:
    def __init__(self) -> None:
        self.clock = time.monotonic
        self._lock = threading.Lock()
        self._own = (None, None)
        self.clear()

    def clear(self) -> None:
        with self._lock:
            self._all: dict[int, dict] = {}
            self._last_msg = None

    def handle(self, msg) -> None:
        t = msg.get_type()
        if t == "GLOBAL_POSITION_INT":
            self._own = (msg.lat / 1e7, msg.lon / 1e7)
        if t != "ADSB_VEHICLE" or not SETTINGS.get("adsb"):
            return
        f = msg.flags
        ok = lambda bit, v: v if f & bit else None      # noqa: E731 — without its flag a field is unknown, not zero
        lat, lon = msg.lat / 1e7, msg.lon / 1e7
        where = f & COORDS and abs(lat) <= 90 and abs(lon) <= 180
        text = msg.callsign if isinstance(msg.callsign, str) else bytes(msg.callsign).decode("ascii", "replace")
        text = "".join(c for c in text.split("\0")[0] if c.isprintable()).strip()
        now = self.clock()
        rec = {
            "icao": msg.ICAO_address, "lat": lat if where else None, "lon": lon if where else None,
            "alt": ok(ALTITUDE, msg.altitude / 1000), "heading": ok(HEADING, msg.heading / 100),
            "speed": ok(VELOCITY, msg.hor_velocity / 100), "climb": ok(VERTICAL, msg.ver_velocity / 100),
            "callsign": ok(CALLSIGN, text) or None, "squawk": ok(SQUAWK, msg.squawk), "simulated": bool(f & SIMULATED),
            "seen": now - msg.tslc,
        }
        with self._lock:
            self._last_msg = now
            rec["alert"] = self._all.get(rec["icao"], {}).get("alert")
            self._all[rec["icao"]] = rec
            self._prune(now)

    def _prune(self, now: float) -> None:
        self._all = {k: a for k, a in self._all.items() if now - a["seen"] < REMOVE_S}
        while len(self._all) > MAX_AIRCRAFT:
            self._all.pop(max(self._all, key=lambda k: self._distance(self._all[k], *self._own)))

    @staticmethod
    def _distance(a: dict, lat, lon) -> float:
        return math.inf if a["lat"] is None or lat is None or lon is None else distance(lat, lon, a["lat"], a["lon"])

    @staticmethod
    def _alert(a: dict, d: float, own_alt: float | None, stale: bool) -> str | None:
        was = a["alert"]
        if stale:
            return None
        if a["alt"] is not None and own_alt is not None and abs(a["alt"] - own_alt) >= VERTICAL_M * (HYSTERESIS if was else 1):
            return None
        if d < CRITICAL_M or (was == "critical" and d <= CRITICAL_M * HYSTERESIS):
            return "critical"
        if d < WARN_M or (was and d <= WARN_M * HYSTERESIS):
            return "warning"
        return None

    def state(self, own: dict) -> dict | None:
        """own: telemetry of our vehicle (lat, lon, alt_amsl)."""
        if not SETTINGS.get("adsb"):
            if self._all:
                self.clear()
            return None
        now, out = self.clock(), []
        with self._lock:
            self._own = (own.get("lat"), own.get("lon"))
            self._prune(now)
            for a in self._all.values():
                age = now - a["seen"]
                d = self._distance(a, *self._own)
                a["alert"] = self._alert(a, d, own.get("alt_amsl"), age >= STALE_S)
                out.append({k: v for k, v in a.items() if k != "seen"} | {
                    "age": round(age, 1), "stale": age >= STALE_S, "dist": None if math.isinf(d) else round(d, 1)})
            receiving = self._last_msg is not None and now - self._last_msg < REMOVE_S
        return {"aircraft": out, "receiving": receiving}


TRAFFIC = Traffic()
