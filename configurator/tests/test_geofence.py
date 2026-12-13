"""Geofence ve rally noktası doğrulaması (MAVLink FENCE/RALLY görev türleri)."""
import pytest
from fastapi.testclient import TestClient

from app import safety
from app.main import app
from app.safety import SafetyError

HOME = {"lat": -35.3632, "lon": 149.1652, "alt": 584}
SQ = [(-35.362, 149.164), (-35.362, 149.167), (-35.365, 149.167), (-35.365, 149.164)]   # evi içine alan kare


def poly(cmd, pts):
    return [{"command": cmd, "lat": a, "lon": b, "p1": len(pts)} for a, b in pts]


def test_inclusion_polygon_around_home_ok():
    assert safety.check_fence(poly(5001, SQ), HOME) == []


def test_home_outside_inclusion_polygon_warns():
    far = [(a + 0.01, b) for a, b in SQ]
    w = safety.check_fence(poly(5001, far), HOME)
    assert w and "DIŞINDA" in w[0]


def test_exclusion_polygon_does_not_warn():
    far = [(a + 0.01, b) for a, b in SQ]
    assert safety.check_fence(poly(5002, far), HOME) == []


@pytest.mark.parametrize("items,msg", [
    (poly(5001, SQ[:2]), "en az 3"),                                                   # 2 köşeli çokgen
    (poly(5001, SQ)[:3], "ardışık"),                                                   # p1=4 ama 3 köşe gelmiş
    (poly(5001, SQ)[:2] + poly(5002, SQ)[2:], "ardışık"),                              # karışık türler
    ([{"command": 5003, "lat": -35.36, "lon": 149.16, "p1": 0}], "yarıçap"),
    ([{"command": 5003, "lat": -35.36, "lon": 149.16, "p1": float("nan")}], "yarıçap"),
    ([{"command": 5000, "lat": 0, "lon": 0}], "0,0"),
    ([{"command": 5000, "lat": -35.36, "lon": 149.16}] * 2, "bir dönüş"),
    ([{"command": 16, "lat": -35.36, "lon": 149.16}], "geofence komutu değil"),
    ([{"command": 5004, "lat": 95, "lon": 149.16, "p1": 50}], "geçersiz koordinat"),
])
def test_bad_fence_rejected(items, msg):
    with pytest.raises(SafetyError) as e:
        safety.check_fence(items, HOME)
    assert msg in str(e.value)


def test_inclusion_circle_home_outside_warns():
    w = safety.check_fence([{"command": 5003, "lat": -35.40, "lon": 149.16, "p1": 100}], HOME)
    assert w and "dairenin" in w[0]


def test_rally_checks():
    ok = [{"command": 5100, "lat": -35.364, "lon": 149.166, "alt": 30}]
    assert safety.check_rally(ok, HOME) == []
    for bad, msg in [({"alt": 0}, "irtifa"), ({"alt": 9999}, "irtifa"), ({"lat": 0, "lon": 0}, "0,0"), ({"command": 16}, "komutu değil")]:
        with pytest.raises(SafetyError) as e:
            safety.check_rally([{**ok[0], **bad}], HOME)
        assert msg in str(e.value)
    assert safety.check_rally([{**ok[0], "lat": -36.5}], HOME)          # >100 km uzak → uyarı


def test_point_in_polygon():
    assert safety.point_in_polygon(-35.3632, 149.1652, SQ)
    assert not safety.point_in_polygon(-35.30, 149.1652, SQ)


def test_fence_api_requires_connection_and_strict_types():
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    h = {"X-GCS-Request": "1"}
    assert c.post("/api/flight/fence", json={"items": [{"command": "5001", "lat": 1, "lon": 1}]}, headers=h).status_code == 422
    assert c.post("/api/flight/rally", json={"items": [{"command": 5100, "lat": 1, "lon": 1, "alt": "30"}]}, headers=h).status_code == 422
    assert c.post("/api/flight/fence", json={"items": []}, headers=h).status_code == 409    # araç bağlı değil
    assert c.post("/api/flight/fence", json={"items": []}).status_code in (403, 400)        # başlıksız istek reddi
