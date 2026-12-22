"""tools/build_metadata.py: apm.pdef.xml -> parameter lists used to validate what is written to the vehicle. No network."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent.parent / "tools" / "build_metadata.py"
spec = importlib.util.spec_from_file_location("unit_build_metadata", TOOL)
bm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bm)


def xml(body: str) -> bytes:
    return f'<?xml version="1.0" encoding="utf-8"?><paramfile><vehicles><parameters name="ArduCopter">{body}</parameters></vehicles></paramfile>'.encode()


def param(name="ArduCopter:ALT", fields=None, values=None, bits=None, human="Alt", doc="Doc"):
    inner = "".join(f'<field name="{k}">{v}</field>' for k, v in (fields or {}).items())
    if values:
        inner += "<values>" + "".join(f'<value code="{k}">{v}</value>' for k, v in values.items()) + "</values>"
    if bits:
        inner += "<bitmask>" + "".join(f'<bit code="{k}">{v}</bit>' for k, v in bits.items()) + "</bitmask>"
    return f'<param name="{name}" humanName="{human}" documentation="{doc}">{inner}</param>'


def one(**kw):
    return bm.convert(xml(param(**kw)))


def test_complete_entry():
    got = one(fields={"Units": "m", "Range": "-5 10.5", "RebootRequired": "True"}, values={"0": "Off", "1": "On"}, bits={"0": "A"})
    assert got == {"ALT": {"h": "Alt", "d": "Doc", "u": "m", "r": [-5.0, 10.5], "v": {"0": "Off", "1": "On"}, "b": {"0": "A"}, "rb": True}}


def test_minimal_entry():
    assert one(name="WP_SPD", human="", doc="") == {"WP_SPD": {"h": "", "d": ""}}


@pytest.mark.parametrize("name,key", [("ArduCopter:RTL_ALT", "RTL_ALT"), ("RTL_ALT", "RTL_ALT"), ("a:b:C", "C")])
def test_vehicle_prefix_is_removed(name, key):
    assert list(one(name=name)) == [key]


@pytest.mark.parametrize("name", ["", "ArduCopter:"])
def test_parameters_without_a_name_are_skipped(name):
    assert one(name=name) == {}


@pytest.mark.parametrize("text,expected", [("0 100", [0, 100]), ("-1 1", [-1, 1]), ("0.5  2e3", [0.5, 2000]), ("0", None), ("", None),
                                           ("low high", None), ("0 high", None), ("0-100", None), ("0 1 2", None)])
def test_range(text, expected):
    assert one(fields={"Range": text})["ALT"].get("r") == expected


@pytest.mark.parametrize("text,reboot", [("True", True), ("true", True), ("TRUE", True), ("False", False), ("", False), ("yes", False)])
def test_reboot_flag(text, reboot):
    assert one(fields={"RebootRequired": text})["ALT"].get("rb", False) is reboot


def test_long_descriptions_are_cut():
    assert len(one(doc="x" * 1000)["ALT"]["d"]) == 400


def test_nested_libraries_are_found_and_a_later_duplicate_wins():
    body = param(name="A") + f"<libraries><parameters>{param(name='B', human='first')}{param(name='B', human='second')}</parameters></libraries>"
    got = bm.convert(xml(body))
    assert set(got) == {"A", "B"} and got["B"]["h"] == "second"


@pytest.mark.parametrize("data", [b"", b"<paramfile><param", b"not xml", b"<html><body>404<br></body></html>"])
def test_broken_download_raises(data):
    with pytest.raises(ET.ParseError):
        bm.convert(data)


@pytest.fixture
def web(tmp_path, monkeypatch):
    calls = []

    def urlopen(url, timeout):
        calls.append((url, timeout))
        return io.BytesIO(xml(param(fields={"Units": "\u00b0"})))
    monkeypatch.setattr(bm.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(bm, "OUT", tmp_path / "out")
    return calls


def test_default_run_writes_every_version_for_both_vehicles(web, tmp_path):
    bm.main([])
    assert sorted(p.name for p in bm.OUT.iterdir()) == [f"{v}-{n}.json" for v in ("copter", "plane") for n in ("4.5", "4.6", "4.7")]
    for url, timeout in web:
        assert url.startswith("https://autotest.ardupilot.org/Parameters/versioned/") and url.endswith("/apm.pdef.xml") and timeout > 0
    data = json.loads((bm.OUT / "plane-4.6.json").read_text(encoding="utf-8"))
    assert data["source"] == "stable-4.6.3" and data["params"]["ALT"]["u"] == "\u00b0"
    assert any("/Plane/stable-4.6.3/" in u for u, _t in web)


def test_version_arguments_override_and_add(web):
    bm.main(["4.7=stable-4.7.9", "4.8=latest"])
    assert json.loads((bm.OUT / "copter-4.7.json").read_text(encoding="utf-8"))["source"] == "stable-4.7.9"
    assert (bm.OUT / "plane-4.8.json").exists() and len(web) == 8
    assert bm.DEFAULT["4.7"] == "stable-4.7.1" and "4.8" not in bm.DEFAULT


def test_failed_download_keeps_the_old_file(web, monkeypatch):
    bm.OUT.mkdir(parents=True)
    (bm.OUT / "copter-4.5.json").write_text("old", encoding="utf-8")

    def fail(url, timeout):
        raise OSError("offline")
    monkeypatch.setattr(bm.urllib.request, "urlopen", fail)
    with pytest.raises(OSError):
        bm.main([])
    assert (bm.OUT / "copter-4.5.json").read_text(encoding="utf-8") == "old"


def test_output_is_utf8_on_every_system(tmp_path):
    code = f"""
import io, importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("m", {str(TOOL)!r}); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.OUT = Path({str(tmp_path)!r})
m.urllib.request.urlopen = lambda url, timeout: io.BytesIO({xml(param(fields={"Units": chr(176)}))!r})
m.main([])
"""
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr[-500:]
    assert json.loads((tmp_path / "copter-4.5.json").read_text(encoding="utf-8"))["params"]["ALT"]["u"] == chr(176)
