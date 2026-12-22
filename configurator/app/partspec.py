"""Part label -> field values: what a no-name part needs is on its label or can be measured.

The helper fields of the catalog (`helper: true`) hold the numbers as they are printed or measured ("22.2 V", "12N14P",
"1045", "40 mV/A"). This module turns them into the fields the rule engine uses. It invents nothing: every value is
plain arithmetic on what the user typed, and the calculation is returned as text for the form.

A value the user typed into the real field wins; if the label says something else, both numbers are reported.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from . import catalog
from .i18n import _, catalog_text

# Accepted nominal voltage per cell: (value for the arithmetic, lowest, highest)
NOMINAL = {"lipo": (3.7, 3.65, 3.75), "lipohv": (3.8, 3.75, 3.9), "liion": (3.6, 3.55, 3.75), "lifepo4": (3.2, 3.15, 3.35)}
EQUAL_ARMS = {1: 4, 2: 6, 3: 8, 4: 4, 5: 3, 7: 3, 12: 6, 14: 10}      # frame class -> arms on a circle
CHIP_TYPE = {"ublox": 2, "nmea": 5, "um980": 24, "um982": 25, "mosaic": 10, "mosaic_h": 26, "trimble": 11, "novatel": 15}
SAME = 0.03            # typed and calculated value closer than this: no message


class Spec:
    """Helper values of one part and the results calculated from them."""

    def __init__(self, cat_id: str, raw: dict) -> None:
        self.raw = raw
        self.fields = {f["id"]: f for f in catalog.category(cat_id)["fields"]}
        shown = {k: raw.get(k) if raw.get(k) not in (None, "") else f.get("default") for k, f in self.fields.items()}
        self.shown = {k for k, f in self.fields.items() if catalog._visible(f, shown)}
        self.out: dict[str, tuple[Any, str]] = {}
        self.force: set[str] = set()
        self.hints: list[str] = []

    def num(self, key: str) -> float | None:
        """Positive number of a field, None if empty, hidden or not a number."""
        if key not in self.shown:
            return None
        v = self.raw.get(key)
        if v in (None, ""):
            v = self.fields[key].get("default")
        if isinstance(v, bool) or not isinstance(v, int | float | str):
            return None
        try:
            v = float(v)
        except ValueError:
            return None
        return v if math.isfinite(v) and v > 0 else None

    def text(self, key: str) -> str:
        v = self.raw.get(key)
        return v.strip() if isinstance(v, str) and key in self.shown else ""

    def any(self, key: str) -> Any:
        v = self.raw.get(key)
        return self.fields[key].get("default") if v in (None, "") else v

    def put(self, key: str, value: float, how: str, digits: int = 2, force: bool = False) -> None:
        f = self.fields[key]
        value = round(value, digits)
        lo, hi = f.get("min"), f.get("max")
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            self.hints.append(_("{how}: outside the possible range of '{f}' ({lo:g}-{hi:g}) — check the entry",
                                how=how, f=catalog_text(f["label"]), lo=lo, hi=hi))
            return
        if key not in self.out:
            self.out[key] = (value, how)
            if force:
                self.force.add(key)


def _battery(s: Spec) -> None:
    chem = s.any("chemistry")
    nom = NOMINAL.get(chem) if isinstance(chem, str) else None
    if not nom:
        return
    volts, cells = s.num("nominal_v"), s.num("cells")
    if volts:
        fits = [n for n in range(1, 25) if nom[1] - 1e-6 <= volts / n <= nom[2] + 1e-6]
        if fits:
            n = min(fits, key=lambda k: abs(volts / k - nom[0]))
            s.put("cells", n, _("{v:g} V / {cell:g} V per cell = {n}S", v=volts, cell=nom[0], n=n), 0)
            cells = cells or n
        elif not cells:
            s.hints.append(_("{v:g} V is not the nominal voltage of a whole number of cells of this chemistry — check the chemistry or enter the cell count", v=volts))
    cell_mah, wh = s.num("cell_mah"), s.num("energy_wh")
    if cell_mah:
        p = s.num("parallel") or 1
        s.put("capacity_mah", cell_mah * p, _("{p:g} parallel cells × {mah:g} mAh", p=p, mah=cell_mah), 0)
    elif s.num("parallel"):
        s.hints.append(_("Cells in parallel: also enter the capacity of one cell"))
    if wh and (volts or cells):
        v = volts or cells * nom[0]
        s.put("capacity_mah", wh / v * 1000, _("{wh:g} Wh / {v:.1f} V", wh=wh, v=v), 0)
    elif wh:
        s.hints.append(_("Energy: also enter the nominal voltage or the cell count"))
    mah = s.num("capacity_mah") or (s.out.get("capacity_mah") or (None,))[0]
    amps = s.num("max_discharge_a")
    if amps and mah:
        s.put("c_rating", amps / (mah / 1000), _("{a:g} A / {ah:g} Ah", a=amps, ah=mah / 1000), 1)
    full = s.num("charge_v")
    if full and cells:
        s.put("cell_max_v", full / cells, _("{v:g} V / {n:g} cells", v=full, n=cells))
    elif full:
        s.hints.append(_("Full charge voltage: also enter the cell count"))


def _motor(s: Spec) -> None:
    code = s.text("winding")
    if code:
        m = re.search(r"(\d{1,2})\s*[NS]\s*(\d{1,2})\s*P", code, re.I)
        poles = int(m[2]) if m else 0
        if poles and poles % 2 == 0:
            s.put("poles", poles, _("{code}: {n} magnet poles", code=m[0].upper(), n=poles), 0)
        else:
            s.hints.append(_("Winding '{code}' not understood (expected for example 12N14P)", code=code[:20]))
    rpm, volts = s.num("noload_rpm"), s.num("noload_v")
    if rpm and volts:
        s.put("kv", rpm / volts, _("{rpm:g} rpm / {v:g} V", rpm=rpm, v=volts), 0)
    elif rpm:
        s.hints.append(_("No-load speed: also enter the voltage of the measurement"))
    watts, volts = s.num("max_power_w"), s.num("power_v")
    if watts and volts:
        s.put("max_current_a", watts / volts, _("{w:g} W / {v:g} V", w=watts, v=volts), 1)
    elif watts:
        s.hints.append(_("Max power: also enter the voltage it was measured with"))


def parse_prop_size(code: str) -> tuple[float, float | None, int | None] | None:
    """'1045', '10x4.5', '5x4.3x3', '51466-3' -> (diameter in, pitch in, blades). None: not understood or ambiguous."""
    t = re.sub(r"(?<=\d),(?=\d)", ".", code.strip().lower().replace("×", "x").replace("*", "x").replace('"', "").replace("”", ""))
    m = re.search(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*x\s*(\d{1,2}(?:\.\d+)?)(?:\s*x\s*([2-8]))?(?![\d.])", t)
    blades = re.search(r"(?<!\d)([2-8])\s*-?\s*blade", t)
    if m:
        d, p, n = float(m[1]), float(m[2]), m[3]
    else:
        m = re.search(r"(?<![\d.])(\d\d)(\d\d)(\d?)(?:\s*[x-]\s*([2-8]))?(?![\d.])", t)
        if not m:
            return None
        head, n = int(m[1]), m[4]
        if m[3]:                       # five digits (51466 = 5.1 x 4.66) are only used for small propellers
            d, p = head / 10, int(m[2] + m[3]) / 100
        elif head < 20:
            d, p = float(head), int(m[2]) / 10
        elif head >= 40:
            d, p = head / 10, int(m[2]) / 10
        else:                          # 2055 is 20 x 5.5 or 2.0 x 5.5
            return None
    n = int(n) if n else int(blades[1]) if blades else None
    return (d, p, n) if 1 <= d <= 60 and 0.5 <= p <= 30 else None


def _propeller(s: Spec) -> None:
    code = s.text("size_code")
    if code:
        size = parse_prop_size(code)
        if size:
            d, p, n = size
            how = _("from '{code}'", code=code[:20])
            s.put("diameter_in", d, how)
            s.put("pitch_in", p, how)
            if n:
                s.put("blades", n, how, 0)
        else:
            s.hints.append(_("Propeller size '{code}' can be read in more than one way — write it as diameter x pitch, for example 10x4.5", code=code[:20]))
    for src, dst in (("diameter_mm", "diameter_in"), ("pitch_mm", "pitch_in")):
        mm = s.num(src)
        if mm:
            s.put(dst, mm / 25.4, _("{mm:g} mm / 25.4", mm=mm))


def _esc(s: Spec) -> None:
    total, n, volts = s.num("total_current_a"), s.num("channels"), s.num("input_v_max")
    if total and n:
        s.put("max_current_a", total / n, _("{a:g} A / {n:g} channels", a=total, n=n), 1)
    elif total:
        s.hints.append(_("Total current: also enter the number of channels"))
    if volts:
        s.put("cells_max", math.floor(volts / 4.2 + 0.02), _("{v:g} V / 4.2 V per cell", v=volts), 0)


def _volt_scale(scale: float) -> float:
    """Betaflight stores 110 (8 bit), INAV 1100 for a multiplier of 11.0."""
    return scale / 10 if scale <= 255 else scale / 100


def parse_divider(text: str) -> float | None:
    """'1K:20K', '10k/1k' -> multiplier of the voltage divider"""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([kKmM]?)\s*(?:ohm|Ω)?\s*[:/]\s*(\d+(?:[.,]\d+)?)\s*([kKmM]?)\s*(?:ohm|Ω)?\s*", text)
    if not m:
        return None
    unit = {"": 1.0, "k": 1e3, "m": 1e6}
    a, b = (float(m[i].replace(",", ".")) * unit[m[i + 1].lower()] for i in (1, 3))
    return (a + b) / min(a, b) if min(a, b) > 0 else None


def _power_module(s: Spec) -> None:
    mv, amps, bf = s.num("mv_per_a"), s.num("full_scale_a"), s.num("bf_current_scale")
    if mv:
        s.put("amp_per_volt", 1000 / mv, _("1000 / {mv:g} mV/A", mv=mv), 3)
    if amps:
        s.put("amp_per_volt", amps / 3.3, _("{a:g} A / 3.3 V", a=amps), 3)
    if bf:
        s.put("amp_per_volt", 10000 / bf, _("10000 / scale {n:g}", n=bf), 3)
    if s.text("divider"):
        mult = parse_divider(s.text("divider"))
        if mult:
            s.put("volt_mult", mult, _("divider {code}", code=s.text("divider")[:20]), 3)
        else:
            s.hints.append(_("Voltage divider '{code}' not understood (expected for example 1K:20K)", code=s.text("divider")[:20]))
    scale = s.num("bf_vbat_scale")
    if scale:
        s.put("volt_mult", _volt_scale(scale), _("voltage scale {n:g}", n=scale), 3)
    for real, shown, dst in (("real_v", "shown_v", "volt_mult"), ("real_a", "shown_a", "amp_per_volt")):
        r, w = s.num(real), s.num(shown)
        if not r or not w:
            continue
        old = s.num(dst) or (s.out.get(dst) or (None,))[0]
        if not old:
            s.hints.append(_("Calibration: '{f}' that was on the vehicle during the measurement is needed", f=catalog_text(s.fields[dst]["label"])))
            continue
        s.out.pop(dst, None)
        s.put(dst, old * r / w, _("calibrated: {old:g} × {r:g} / {w:g}", old=old, r=r, w=w), 3, force=True)


def _flight_controller(s: Spec) -> None:
    v, a = s.num("bf_vbat_scale"), s.num("bf_current_scale")
    if v:
        s.put("board_volt_mult", _volt_scale(v), _("voltage scale {n:g}", n=v), 3)
    if a:
        s.put("board_amp_pervlt", 10000 / a, _("10000 / scale {n:g}", n=a), 3)


def _frame(s: Spec) -> None:
    arm, side = s.num("arm_mm"), s.num("side_mm")
    if arm:
        s.put("wheelbase_mm", 2 * arm, _("2 × {mm:g} mm", mm=arm), 0)
    if side:
        n = EQUAL_ARMS.get(int(s.num("frame_class") or 0))
        if n:
            s.put("wheelbase_mm", side / math.sin(math.pi / n), _("{mm:g} mm between motors, {n} arms", mm=side, n=n), 0)


def _gps(s: Spec) -> None:
    chip = s.any("chip")
    if "chip" in s.shown and isinstance(chip, str) and chip in CHIP_TYPE:
        s.put("gps_type", CHIP_TYPE[chip], _("from the receiver chip"), 0)


def _rangefinder(s: Spec) -> None:
    volts, far = s.num("analog_v_max"), s.num("max_m")
    if volts and far:
        s.put("scaling", far / volts, _("{m:g} m / {v:g} V", m=far, v=volts), 3)


RULES: dict[str, Callable[[Spec], None]] = {
    "battery": _battery, "motor": _motor, "propeller": _propeller, "esc": _esc, "power_module": _power_module,
    "flight_controller": _flight_controller, "frame": _frame, "gps": _gps, "rangefinder": _rangefinder}


def derive(cat_id: str, raw: dict) -> tuple[dict, list[dict], list[str]]:
    """One part -> (copy with the calculated values, [{field, value, how}], messages)"""
    rule = RULES.get(cat_id)
    if not rule:
        return raw, [], []
    s = Spec(cat_id, raw)
    if not any(raw.get(k) not in (None, "") for k, f in s.fields.items() if f.get("helper")):
        return raw, [], []
    rule(s)
    new, done, messages = dict(raw), [], list(s.hints)
    for key, (value, how) in s.out.items():
        f, typed = s.fields[key], raw.get(key)
        empty = typed in (None, "") or str(typed) == str(f.get("default"))
        if not empty and key not in s.force:
            old = s.num(key)
            if old is not None and abs(old - value) > SAME * max(abs(old), abs(value)):
                messages.append(_("'{f}': {old:g} was entered, but the label gives {v:g} ({how}); the entered value is used",
                                  f=catalog_text(f["label"]), old=old, v=value, how=how))
            continue
        new[key] = int(value) if f["type"] == "select" else value
        done.append({"field": key, "value": new[key], "how": how})
    return new, done, messages


def apply(components: dict) -> tuple[dict, list[dict], list[tuple[str, int, str]]]:
    """Whole build -> (components with the calculated values, derived values for the form, (category, index, message))"""
    out, derived, messages = dict(components), [], []
    for cat_id in RULES:
        raw = components.get(cat_id)
        items = [x for x in catalog.instances(raw) if isinstance(x, dict)] if isinstance(raw, dict | list) else []
        if not items or (isinstance(raw, list) and len(items) != len([x for x in raw if x])):
            continue
        new = []
        for i, item in enumerate(items):
            values, done, notes = derive(cat_id, item)
            new.append(values)
            derived += [{"cat": cat_id, "i": i, **d} for d in done]
            messages += [(cat_id, i, m) for m in notes]
        out[cat_id] = new[0] if isinstance(raw, dict) else new
    return out, derived, messages
