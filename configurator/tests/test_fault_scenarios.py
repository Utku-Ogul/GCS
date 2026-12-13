"""Arıza senaryoları — tests/safety/single_faults.yaml + combined_faults.yaml (kodu görmeyen Codex ajanları yazdı).

1) Senaryo dosyaları biçime uyuyor mu (kaynak, olay adları, zaman sırası, SITL tarifi).
2) Yapılandırıcının ürettiği "güvenli" failsafe ayarı senaryoların varsaydığı güvenli ayarla çelişiyor mu.
3) (isteğe bağlı, GCS_SITL=1) Çalışan SITL + yapılandırıcı sunucusu ile uçtan uca: operatör ekranı kapanınca
   sunucu heartbeat'i keser ve araç GCS failsafe ile RTL'e geçer.
"""
import json
import os
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

from app import rules
from golden_adapter import check

SAFETY = Path(__file__).parent / "safety"
FILES = {"single_faults.yaml": "single", "combined_faults.yaml": "combined"}
EVENTS = {"rc_loss", "rc_restore", "gcs_link_loss", "gcs_link_restore", "battery_low", "battery_critical",
          "battery_cell_failure", "gps_loss", "gps_glitch", "gps_restore", "compass_interference",
          "ekf_variance_high", "motor_failure", "vibration_high", "fence_breach_alt", "fence_breach_radius",
          "terrain_conflict", "wind_gust", "payload_change", "fc_reboot", "operator_command", "mavlink_spoof",
          "network_exposure", "other"}


def _load():
    out = []
    for f, kind in FILES.items():
        for s in yaml.safe_load((SAFETY / f).read_text())["scenarios"]:
            out.append((f, kind, s))
    return out


SCEN = _load()
IDS = [s["id"] for _, _, s in SCEN]


# ------------------------------------------------------------------ 1) biçim
def test_ids_unique_and_enough():
    assert len(IDS) == len(set(IDS))
    assert sum(k == "single" for _, k, _ in SCEN) >= 14 and sum(k == "combined" for _, k, _ in SCEN) >= 14


@pytest.mark.parametrize("f,kind,s", SCEN, ids=IDS)
def test_scenario_format(f, kind, s):
    assert s["kind"] == kind
    assert s["severity"] in ("catastrophic", "hazardous", "major", "minor")
    ev = s["events"]
    assert ev and all(e["event"] in EVENTS for e in ev), [e["event"] for e in ev]
    ts = [float(e["t_s"]) for e in ev]
    assert ts == sorted(ts), "olaylar zaman sırasında değil"
    if kind == "combined":
        assert len({e["event"] for e in ev}) >= 2 or len(ev) >= 2, "birleşik senaryoda tek olay"
    for name, e in (s.get("config") or {}).items():
        assert str(e.get("source", "")).startswith("http"), f"{name} kaynaksız"
    veh = s["expected"]["vehicle"]
    assert veh and any(str(v.get("source", "")).startswith("http") for v in veh if isinstance(v, dict))
    assert s["must_not"] and s["sitl"]["steps"]


def test_event_coverage():
    seen = {e["event"] for _, _, s in SCEN for e in s["events"]}
    need = {"rc_loss", "gcs_link_loss", "battery_low", "battery_critical", "gps_loss", "gps_glitch",
            "compass_interference", "vibration_high", "motor_failure", "fence_breach_alt", "fence_breach_radius",
            "fc_reboot", "rc_restore"}
    assert need <= seen, need - seen


# ------------------------------------------------------------------ 2) üretilen güvenli ayar
STD = {   # GPS + RC + telemetri radyolu standart 10" quad
    "frame": {"frame_class": 1, "frame_type": 1},
    "flight_controller": {"ports": "TELEM1=1, TELEM2=2, GPS1=3, GPS2=4, TELEM3=5", "iomcu": True, "can_ports": 2},
    "esc": {"protocol": "dshot600", "firmware": "blheli32"},
    "motor": {"kv": 880, "poles": 14},
    "propeller": {"diameter_in": 10},
    "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}],
    "power_module": [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0}],
    "gps": [{"interface": "uart", "port": "GPS1", "gps_type": 1}],
    "rc_receiver": [{"protocol": "crsf", "port": "TELEM2"}],
    "telemetry": [{"port": "TELEM1", "baud": 57}],
}


@pytest.fixture(scope="module", params=["4.6", "4.7"])
def gen(request):
    r = rules.generate(STD, {"failsafes": True, "fence": True}, request.param)
    assert not r["errors"], r["errors"]
    return request.param, {p["name"]: p["value"] for p in r["params"]}


def _scenario_values(name):
    vals = set()
    for _, _, s in SCEN:
        e = (s.get("config") or {}).get(name)
        if e and "value" in e:
            vals.add(float(e["value"]))
    return vals


@pytest.mark.parametrize("name", ["FS_THR_ENABLE", "FS_GCS_ENABLE", "BATT_FS_LOW_ACT", "BATT_FS_CRT_ACT",
                                  "FENCE_ENABLE", "FENCE_ACTION"])
def test_failsafe_on_and_matches_scenarios(gen, name):
    """Senaryoların 'güvenli' saydığı failsafe'ler açık ve senaryolarda geçen bir eylemle kurulu olmalı."""
    _, p = gen
    assert p.get(name) not in (None, 0), f"{name} üretilmedi/kapalı"
    allowed = _scenario_values(name) - {0.0}
    assert p[name] in allowed, f"{name}={p[name]} senaryolardaki güvenli değerlerde değil: {sorted(allowed)}"


def test_gcs_failsafe_watches_this_gcs(gen):
    """gcs_loss_*: araç GCS failsafe'te yalnız SYSID_MYGCS/MAV_GCS_SYSID istasyonunu izler."""
    from app.vehicle import SOURCE_SYSTEM
    v, p = gen
    name = "MAV_GCS_SYSID" if v >= "4.7" else "SYSID_MYGCS"
    assert p.get(name) == SOURCE_SYSTEM


def test_battery_thresholds_ordered(gen):
    """battery_*: arm > düşük > kritik eşik sırası (senaryo örnekleri 11.5 > 10.8 > 10.2 deseninde)."""
    _, p = gen
    assert p["BATT_ARM_VOLT"] > p["BATT_LOW_VOLT"] > p["BATT_CRT_VOLT"] > 0


def test_generated_values_within_scenario_ranges(gen):
    """Senaryoların aralık (min/max) verdiği parametrelerde üretilen değer aralıkta olmalı."""
    _, p = gen
    bad = {}
    for _, _, s in SCEN:
        for name, e in (s.get("config") or {}).items():
            if name in p and ("min" in e or "max" in e):
                err = check(e, p[name])
                if err:
                    bad[f"{s['id']}:{name}"] = err
    assert not bad, bad


# ------------------------------------------------------------------ 3) SITL uçtan uca
SITL = os.environ.get("GCS_SITL") == "1"
BASE = os.environ.get("GCS_URL", "http://127.0.0.1:8080")


_VIEW: dict = {}      # son okunan mod: testi gerçek bir operatör ekranı gibi davranır


def _req(path, body=None, method=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if body is not None else "GET"),
                               headers={"Content-Type": "application/json", "X-GCS-Request": "1", **_VIEW})
    with urllib.request.urlopen(r, timeout=20) as resp:
        out = json.loads(resp.read() or b"null")
    if path.startswith("/api/flight") and isinstance(out, dict) and "mode" in out:
        _VIEW.update({"X-GCS-Seen-Mode": str(out["mode"]), "X-GCS-Seen-Age-Ms": "100"})
    return out


def _state():
    return _req("/api/flight?observer=1")


def _wait(pred, timeout, keep_presence=True):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = _req("/api/flight") if keep_presence else _state()
        if pred(st):
            return st
        time.sleep(0.5)
    return None


@pytest.mark.skipif(not SITL, reason="GCS_SITL=1 ve çalışan SITL + yapılandırıcı sunucusu gerekir")
def test_sitl_operator_screen_closed_triggers_gcs_failsafe():
    """single_faults: gcs_loss_auto_return + host_client: browser_closed_during_* —
    operatör ekranı kapanır → sunucu heartbeat'i keser → araç FS_GCS_TIMEOUT sonra RTL."""
    st = _req("/api/flight")
    if not st.get("connected"):
        _req("/api/vehicle/connect", {"url": "udpin:0.0.0.0:14551"})
        assert _wait(lambda s: s.get("connected") and s.get("params_complete"), 90)
    names = {x["name"] for x in _req("/api/vehicle/params")}
    sid = "MAV_GCS_SYSID" if "MAV_GCS_SYSID" in names else "SYSID_MYGCS"
    for name, val in (("FS_GCS_ENABLE", 1), (sid, 254), ("FS_GCS_TIMEOUT", 5)):
        _req("/api/vehicle/param", {"name": name, "value": val, "confirm": True})
    _req("/api/flight/mode", {"mode": "GUIDED"})
    assert _wait(lambda s: s.get("gps_ok", True) and s["telemetry"].get("ekf_ok"), 60), "EKF hazır değil"
    _req("/api/flight/arm", {"arm": True})
    _req("/api/flight/takeoff", {"alt": 10})
    assert _wait(lambda s: (s["telemetry"].get("alt") or 0) > 8, 40), "kalkış olmadı"

    t0 = time.monotonic()                       # operatör ekranı kapandı: artık yalnız gözlemci okuması
    st = _wait(lambda s: s.get("mode") in ("RTL", "LAND", "SMART_RTL"), 25, keep_presence=False)
    dt = time.monotonic() - t0
    assert st, "araç GCS failsafe'e geçmedi (heartbeat sürüyor olabilir)"
    assert st["heartbeat_suspended"] is True
    assert 5 <= dt <= 15, f"failsafe {dt:.1f} sn'de (beklenen ~3 sn varlık + 5 sn FS_GCS_TIMEOUT)"

    # operatör geri döndü: sunucu kendi başına mod değiştirmemiş olmalı; inişi bekle
    _req("/api/flight/mode", {"mode": "LAND"})
    assert _wait(lambda s: not s.get("armed"), 90), "iniş sonrası disarm olmadı"
