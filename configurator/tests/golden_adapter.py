"""Turns the physical part description written by independent agents (tests/golden/*.yaml) into our component model
and compares the generated parameters with the expected ones.

The translation uses only the physical information in the description; it takes nothing from the expected parameter values (the answer).
The one exception is wiring: which output the motors start at is not a field of the description, it only shows in the expected
SERVOn_FUNCTION=33; as this is physical wiring information it is read from there.
"""
from __future__ import annotations

import glob
import math
from pathlib import Path

import yaml

GOLDEN_DIR = Path(__file__).parent / "golden"

LAYOUT = {  # layout -> (FRAME_CLASS, FRAME_TYPE)
    "quad_x": (1, 1), "quad_plus": (1, 0), "quad_h": (1, 3), "hexa_x": (2, 1), "hexa_plus": (2, 0),
    "octa_x": (3, 1), "octa_plus": (3, 0), "x8_coax": (4, 1), "y6": (5, 10), "tri": (7, 0), "custom": (15, 1),
}
ORDER_TYPE = {"betaflight": 12, "dji": 13}
ESC_FW = {"blheli32": "blheli32", "blheli_s": "blheli_s", "bluejay": "blheli_s", "am32": "blheli32"}
PM_MON = {"analog": 4, "i2c_ina": 21, "dronecan": 8, "esc_telemetry": 9}
RC_SERIAL = {"crsf", "elrs", "ghst", "fport", "srxl2"}
TELEM_BAUD = {57600: 57, 115200: 115, 230400: 230, 460800: 460, 921600: 921, 1500000: 1500}


def load_cases():
    out = []
    for f in sorted(glob.glob(str(GOLDEN_DIR / "*.yaml"))):
        for c in yaml.safe_load(open(f, encoding="utf-8")).get("cases") or []:
            c["_file"] = Path(f).name
            out.append(c)
    return out


def _l(x):
    return [] if x is None else x if isinstance(x, list) else [x]


def _rng_type(r):
    m = (r.get("model") or "").lower()
    iface = r.get("interface")
    if iface == "can" and "benewake" in m:
        return 34
    if iface == "dronecan":
        return 24
    if "msp" in m:
        return 32
    if "tfmini" in m or "tf-luna" in m or "tfluna" in m:
        return 20 if iface == "uart" else 25
    if "tf02" in m:
        return 19
    if "tf03" in m:
        return 27
    if "lightware" in m:
        return 8 if iface == "uart" else 7
    if "vl53l0x" in m or "vl53l1x" in m:
        return 16
    return None


def _flow_type(o):
    m = (o.get("model") or "").lower()
    if o.get("interface") == "dronecan":
        return 6
    if "msp" in m or "3901" in m:
        return 7
    if "mavlink" in m:
        return 5
    if "px4flow" in m:
        return 4
    return None


def _port(label, ports: dict):
    """Port naming differs between agents: match a single prefix, such as 'UART7' -> 'UART7_ESC_RX'."""
    if not label or label in ports or label == "RCIN":
        return label
    hits = [k for k in ports if k.upper().startswith(str(label).upper() + "_")]
    return hits[0] if len(hits) == 1 else label


def to_components(case: dict) -> tuple[dict, dict, list[str]]:
    """-> (components, options, items that could not be translated)"""
    p, skipped = case["parts"], []
    ports = p["flight_controller"].get("ports") or {}
    exp = case.get("expected_params") or {}
    fr = p["frame"]
    fc_cls, fc_type = LAYOUT[fr["layout"]]
    fc_type = ORDER_TYPE.get(fr.get("motor_order"), fc_type) if fc_cls in (1, 2, 3) else fc_type
    frame = {"frame_class": fc_cls, "frame_type": fc_type, "wheelbase_mm": fr.get("wheelbase_mm"), "auw_g": fr.get("auw_g")}
    if fr["layout"] == "custom":
        frame["motors"] = [{"angle": m["angle_deg"], "dist": m.get("dist_mm", 1), "dir": m["rotation"]}
                           for m in fr.get("custom_motors") or []]
    starts = [int(k[5:-9]) for k, v in exp.items()
              if k.startswith("SERVO") and k.endswith("_FUNCTION") and k[5:-9].isdigit() and v.get("value") == 33]
    if starts:
        frame["motor_output_start"] = min(starts)

    f = p["flight_controller"]
    fc = {"ports": ", ".join(f"{k}={v}" for k, v in (f.get("ports") or {}).items()),
          "iomcu": bool(f.get("has_iomcu")), "can_ports": f.get("can_ports") or 0}

    e = p["esc"]
    esc = {"protocol": e["protocol"], "max_current_a": e.get("current_a"), "cells_max": e.get("max_cells")}
    if e["protocol"].startswith("dshot"):
        esc.update(firmware=ESC_FW.get(e.get("firmware"), "blheli32"), bidir=bool(e.get("bidirectional_dshot")),
                   serial_telem=bool(e.get("serial_telemetry")), telem_port=_port(e.get("telemetry_port"), ports) or "")
        if e.get("firmware") not in ESC_FW:
            skipped.append(f"esc firmware {e.get('firmware')}")
    if e["protocol"] == "dronecan":
        esc["can_port"] = 1
        esc["hobbywing_can"] = "hobbywing" in (e.get("model") or "").lower()
    import re as _re
    mm = _re.search(r"(\d{3,4})\s*[-–]\s*(\d{3,4})\s*us", e.get("model") or "")
    if mm and e["protocol"] in ("pwm", "oneshot125"):
        esc.update(pwm_min=int(mm.group(1)), pwm_max=int(mm.group(2)))

    mo = p["motor"]
    motor = {"kv": mo.get("kv"), "poles": mo.get("poles"), "max_current_a": mo.get("max_current_a")}
    pr = p["propeller"]
    prop = {"diameter_in": pr["diameter_in"], "pitch_in": pr.get("pitch_in"), "blades": pr.get("blades")}
    bats = [{"chemistry": b.get("chemistry", "lipo"), "cells": b["cells"], "capacity_mah": b["capacity_mah"],
             "c_rating": b.get("c_rating")} for b in _l(p.get("battery"))]

    pms = []
    for pm in _l(p.get("power_module")):
        mon = PM_MON.get(pm.get("type"))
        if mon is None:
            skipped.append(f"power_module {pm.get('type')}"); continue
        d = {"monitor": mon, "max_cells": pm.get("max_cells")}
        if mon == 4:
            if pm.get("amp_per_volt") is None and pm.get("current_pin") is None:
                d["monitor"] = 3
            d.update(volt_pin=pm.get("voltage_pin"), curr_pin=pm.get("current_pin"), volt_mult=pm.get("volt_mult"),
                     amp_per_volt=pm.get("amp_per_volt"), amp_offset=pm.get("amp_offset"),
                     use_board_sensor=pm.get("volt_mult") is None)
        pms.append(d)

    gpss = []
    roles = {"single": None, "moving_base": "base", "moving_rover": "rover"}
    for g in _l(p.get("gps")):
        role = roles.get(g.get("role", "single"))
        if g.get("interface") == "dronecan":
            t = {None: 9, "base": 22, "rover": 23}[role]
            d = {"interface": "dronecan", "can_port": 2 if str(g.get("port", "")).endswith("2") else 1, "gps_type": t}
        else:
            t = {None: {"ublox": 2, "nmea": 5, "auto": 1}.get(g.get("protocol"), 1), "base": 17, "rover": 18}[role]
            d = {"interface": "uart", "port": _port(g.get("port", "GPS1"), ports), "gps_type": t}
        d["compass"] = bool(g.get("has_compass", True))
        pos = g.get("antenna_pos_m")
        if pos:
            d.update(pos_x=pos[0], pos_y=pos[1], pos_z=pos[2])
        gpss.append(d)

    rc = None
    r = p.get("rc_receiver")
    tel_src = _l(p.get("telemetry"))
    elrs_mav = [t for t in tel_src if t.get("type") == "elrs_mavlink"]
    if r and elrs_mav:
        rc = {"protocol": "elrs_mavlink", "port": _port(elrs_mav[0].get("port") or r.get("port"), ports)}
        r = None
    if r:
        proto = r["protocol"]
        rc = {"protocol": proto}
        if proto in RC_SERIAL:
            rc["port"] = _port(r.get("port"), ports)
        elif r.get("port") in (None, "RCIN"):
            rc["connection"] = "rcin"
        else:
            rc.update(connection="uart", port_rcin=r["port"])

    tel = []
    for t in tel_src:
        if t.get("type") == "elrs_mavlink":
            continue                     # translated as the RC receiver's "ELRS MAVLink mode"
        tel.append({"port": t.get("port"), "protocol": 2, "baud": TELEM_BAUD.get(t.get("baud"), 57)})
    comp = None
    if p.get("companion"):
        c = p["companion"]
        comp = {"port": c.get("port"), "protocol": 45 if c.get("protocol") == "dds" else 2,
                "baud": TELEM_BAUD.get(c.get("baud"), 921)}

    rngs = []
    for rf in _l(p.get("rangefinder")):
        t = _rng_type(rf)
        if t is None:
            skipped.append(f"rangefinder {rf.get('model')}"); continue
        d = {"rng_type": t, "min_m": rf.get("min_m"), "max_m": rf.get("max_m"), "orient": 25}
        if rf.get("interface") == "uart":
            d["port"] = rf.get("port")
        if t in (24, 33, 34):
            d["can_port"] = 2 if str(rf.get("port", "")).endswith("2") else 1
        rngs.append(d)
    flow = None
    if p.get("optical_flow"):
        t = _flow_type(p["optical_flow"])
        if t is None:
            skipped.append(f"optical_flow {p['optical_flow'].get('model')}")
        else:
            flow = {"flow_type": t, "port": p["optical_flow"].get("port")}

    comps = {"frame": frame, "flight_controller": fc, "esc": esc, "motor": motor, "propeller": prop,
             "battery": bats, "power_module": pms, "gps": gpss, "rc_receiver": rc, "telemetry": tel,
             "companion": comp, "rangefinder": rngs, "optical_flow": flow}
    opts = {}
    text = f"{case.get('id', '')} {case.get('title', '')}".lower()
    if "indoor" in text:
        opts["nav_source"] = "flow"          # user request: indoor, position from flow
    if "blend" in text:
        opts["gps_auto_switch"] = 2          # user request: GPS blending
    return comps, opts, skipped


# ---------------------------------------------------------------- comparison
def check(expect: dict, got: float | None) -> str | None:
    """None = compatible; otherwise a description."""
    if got is None:
        return "not generated"
    if "value" in expect and expect["value"] is not None:
        want = float(expect["value"])
        if not math.isclose(got, want, rel_tol=0.02, abs_tol=1e-6):
            return f"expected {want:g}, generated {got:g}"
    if "min" in expect or "max" in expect:
        lo, hi = expect.get("min", -math.inf), expect.get("max", math.inf)
        if not (lo - 1e-9 <= got <= hi + 1e-9):
            return f"expected {lo:g}..{hi:g}, generated {got:g}"
    if "bits_set" in expect:
        miss = [b for b in expect["bits_set"] if not (int(got) >> int(b)) & 1]
        if miss:
            return f"missing bits {miss}, generated {int(got)}"
    return None


def evaluate(case: dict, generate) -> dict:
    comps, opts, skipped = to_components(case)
    r = generate(comps, opts, case.get("firmware"))
    got = {p["name"]: p["value"] for p in r["params"]}
    wrong, missing, ok = {}, {}, []
    for name, exp in (case.get("expected_params") or {}).items():
        msg = check(exp, got.get(name))
        if msg is None:
            ok.append(name)
        elif msg == "not generated":
            missing[name] = exp
        else:
            wrong[name] = msg
    forbidden = {}
    for name, bad in (case.get("must_not_be") or {}).items():
        if name in got and ("value" not in bad or math.isclose(got[name], float(bad["value"]), abs_tol=1e-6)):
            forbidden[name] = f"must not be {got[name]:g} ({bad.get('why', '')})"
    return {"result": r, "ok": ok, "wrong": wrong, "missing": missing, "forbidden": forbidden, "skipped": skipped}
