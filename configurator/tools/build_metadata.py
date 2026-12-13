#!/usr/bin/env python3
"""ArduPilot resmi parametre tanımlarını (apm.pdef.xml) indirip sıkıştırılmış JSON'a çevirir.

    python tools/build_metadata.py                 # varsayılan sürümler
    python tools/build_metadata.py 4.7=stable-4.7.1

Çıktı: data/metadata/copter-<major.minor>.json
  { "FRAME_CLASS": {"h": başlık, "d": açıklama, "u": birim, "r": [min,max],
                    "v": {kod: ad}, "b": {bit: ad}, "rb": reboot_gerekli}, ... }
"""
import json
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = "https://autotest.ardupilot.org/Parameters/versioned/Copter/{tag}/apm.pdef.xml"
DEFAULT = {"4.5": "stable-4.5.7", "4.6": "stable-4.6.3", "4.7": "stable-4.7.1"}
OUT = Path(__file__).resolve().parent.parent / "data" / "metadata"


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def convert(xml_bytes: bytes) -> dict:
    root = ET.fromstring(xml_bytes)
    out = {}
    for p in root.iter("param"):
        name = p.get("name", "").split(":")[-1]
        if not name:
            continue
        fields = {f.get("name"): (f.text or "") for f in p.findall("field")}
        e = {"h": p.get("humanName", ""), "d": (p.get("documentation") or "")[:400]}
        if fields.get("Units"):
            e["u"] = fields["Units"]
        if fields.get("Range"):
            lo, _, hi = fields["Range"].partition(" ")
            if _num(lo) is not None and _num(hi) is not None:
                e["r"] = [_num(lo), _num(hi)]
        vals = {v.get("code"): v.text for v in p.iter("value")}
        if vals:
            e["v"] = vals
        bits = {b.get("code"): b.text for b in p.iter("bit")}
        if bits:
            e["b"] = bits
        if fields.get("RebootRequired", "").lower() == "true":
            e["rb"] = True
        out[name] = e
    return out


def main(argv):
    versions = dict(DEFAULT)
    for a in argv:
        k, _, v = a.partition("=")
        versions[k] = v
    OUT.mkdir(parents=True, exist_ok=True)
    for ver, tag in versions.items():
        url = BASE.format(tag=tag)
        print(f"{ver}: {url}")
        with urllib.request.urlopen(url, timeout=60) as r:
            data = convert(r.read())
        dst = OUT / f"copter-{ver}.json"
        dst.write_text(json.dumps({"source": tag, "params": data}, ensure_ascii=False, separators=(",", ":")))
        print(f"  -> {dst.name}: {len(data)} parametre")


if __name__ == "__main__":
    main(sys.argv[1:])
