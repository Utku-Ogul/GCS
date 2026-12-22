"""quadplane_adsb.yaml, area "adsb". The events and numbers are read from the file; the expectations are written out here."""
from pathlib import Path

import pytest
import yaml

from app.adsb import TRAFFIC
from app.flight import FLIGHT
from app.settings import SETTINGS
from fakes import fake_vehicle
from feature_utils import Clock, Encoder, hdr, mav

CASES = {c["id"]: c for c in yaml.safe_load((Path(__file__).parent / "quadplane_adsb.yaml").read_text(encoding="utf-8"))["cases"]}


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(TRAFFIC, "clock", c)
    TRAFFIC.clear()
    SETTINGS.force(adsb=True)
    yield c
    TRAFFIC.clear()


@pytest.fixture
def own():
    with fake_vehicle(pos=(0.0, 0.0), home=None) as fv:
        FLIGHT.t["alt_amsl"] = 100.0
        yield fv
        FLIGHT.t.pop("alt_amsl", None)


def report(**d):
    """An ADSB_VEHICLE that went over the wire (so the NUL padding and integer types are real)."""
    cs = d.get("callsign", "").encode()
    raw = Encoder().adsb_vehicle(
        d["ICAO_address"], d.get("lat", 0), d.get("lon", 0), d.get("altitude_type", 0), d.get("altitude", 0), d.get("heading", 0),
        d.get("hor_velocity", 0), d.get("ver_velocity", 0), cs, d.get("emitter_type", 0), d.get("tslc", 0), d.get("flags", 0),
        d.get("squawk", 0))
    TRAFFIC.handle(mav.MAVLink(None).parse_buffer(raw)[0])


def deliver(case, n):
    """The n-th ADSB_VEHICLE event of a case."""
    ev = [w["data"] for w in CASES[case]["when"] if "ADSB_VEHICLE" in w["action"] and "burst" not in w["action"]]
    report(**ev[n])


def view():
    s = TRAFFIC.state(FLIGHT.t)
    return {a["icao"]: a for a in s["aircraft"]}, s


def level(icao):
    return view()[0][icao]["alert"]


def test_adsb_disabled(clock, own, client):
    SETTINGS.force(adsb=False)
    assert SETTINGS.default("adsb") is False
    deliver("adsb_disabled", 0)
    assert TRAFFIC.state(FLIGHT.t) is None
    assert client.get("/api/flight", headers=hdr()).json()["traffic"] is None
    SETTINGS.force(adsb=True)
    assert view()[1] == {"aircraft": [], "receiving": False}


def test_adsb_no_receiver(clock, own):
    clock.t += 5
    assert view()[1] == {"aircraft": [], "receiving": False}


def test_adsb_wire_units(clock, own):
    deliver("adsb_wire_units", 0)
    a = view()[0][11259375]
    assert (a["lat"], a["lon"]) == (45.6789012, -12.3456789)
    assert (a["alt"], a["heading"], a["speed"], a["climb"]) == pytest.approx((1234.567, 271.23, 123.45, -3.75))
    assert a["age"] == 4 and a["callsign"] == "TEST123"


def test_adsb_invalid_fields(clock, own):
    deliver("adsb_invalid_fields", 0); deliver("adsb_invalid_fields", 1)
    a, b = view()[0][11259375], view()[0][11259376]
    assert a["lon"] == 0.03 and a["speed"] == 0
    assert [a[k] for k in ("alt", "heading", "climb", "callsign", "squawk")] == [None] * 5
    assert b["lat"] is None and b["lon"] is None and b["climb"] == -3 and b["speed"] is None and b["alert"] is None


def test_adsb_icao_identity(clock, own):
    for i in range(3):
        deliver("adsb_icao_identity", i)
    a = view()[0]
    assert {k: (v["lon"], v["callsign"]) for k, v in a.items()} == {11259375: (0.031, "BRAVO"), 11259376: (0.032, "BRAVO")}


def test_adsb_track_age(clock, own):
    deliver("adsb_track_age", 0)
    t0 = clock.t
    seen = []
    for t in (9.9, 10.1, 29.9, 30, 30.1):
        clock.t = t0 + t
        a = view()[0].get(11259375)
        seen.append(a and a["stale"])
    assert seen == [False, True, True, None, None]


def test_adsb_horizontal_thresholds(clock, own):
    for i in range(4):
        deliver("adsb_horizontal_thresholds", i)
    assert [level(i) for i in (101, 102, 103, 104)] == [None, "warning", "warning", "critical"]
    assert own.sent == []


def test_adsb_vertical_boundary(clock, own):
    for i in range(4):
        deliver("adsb_vertical_boundary", i)
    assert [level(i) for i in (101, 102, 103, 104)] == ["critical", None, None, None]


def test_adsb_unknown_altitude(clock, own):
    deliver("adsb_unknown_altitude", 0)
    assert view()[0][101]["alt"] is None and level(101) == "warning"
    FLIGHT.t["alt_amsl"] = None
    deliver("adsb_unknown_altitude", 1)
    assert level(102) == "critical"


def test_adsb_horizontal_hysteresis(clock, own):
    got = []
    for i in range(5):
        deliver("adsb_horizontal_hysteresis", i)
        got.append(level(11259375)); clock.t += 1
    assert got == ["critical", "critical", "warning", "warning", None]


def test_adsb_stale_alert_gate(clock, own):
    deliver("adsb_stale_alert_gate", 0)
    clock.t += 11; FLIGHT.t["lon"] = 0.029; clock.t += 1
    assert level(11259375) is None and view()[0][11259375]["stale"]
    deliver("adsb_stale_alert_gate", 1); clock.t += 1
    assert level(11259375) is None
    deliver("adsb_stale_alert_gate", 2); clock.t += 1
    assert level(11259375) == "critical"


def test_adsb_nearest_capacity(clock, own):
    for i in range(200):
        report(ICAO_address=1001 + i, lon=300000 + 1000 * i, altitude_type=1, altitude=100000, flags=3)
    deliver("adsb_nearest_capacity", 0)
    a = view()[0]
    assert len(a) == 200 and 2001 in a and 1200 not in a
    deliver("adsb_nearest_capacity", 1)
    assert set(view()[0]) == set(range(1001, 1200)) | {2001}


def test_adsb_callsign_text(clock, own):
    report(ICAO_address=1, lon=300000, flags=19, callsign="<b>X</b>")
    assert view()[0][1]["callsign"] == "<b>X</b>"             # shown with esc() in web/adsb.js, checked in the browser
    src = (Path(__file__).parents[2] / "web" / "adsb.js").read_text(encoding="utf-8")
    assert "esc(a.callsign" in src


def test_adsb_antimeridian(clock, own):
    FLIGHT.t["lon"] = 179.999
    deliver("adsb_antimeridian", 0)
    a = view()[0][11259375]
    assert a["lon"] == -179.999 and a["dist"] == pytest.approx(222, abs=1.5) and a["alert"] == "critical"


def test_reports_reach_the_store_through_the_link(clock, own):
    from app.vehicle import VEHICLE
    assert TRAFFIC.handle in VEHICLE.hooks
