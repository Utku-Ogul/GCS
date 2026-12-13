"""Bağımsız referans vakaları (tests/golden/*.yaml) — kodu görmeyen ajanların ArduPilot belgelerinden çıkardığı
beklenen parametrelerle kural motorunun çıktısını karşılaştırır. Ayrıntı: tests/golden/README.md"""
import pytest

from app import rules
from golden_adapter import check, evaluate, load_cases

CASES = load_cases()

# Kaynakların kendi arasında çeliştiği değerler (test katı değil, belgelenir):
DISPUTED = {
    # 4.7 wiki ve Mission Planner: 10" = 270 deg/s/s (360 - 9·çap); eski wiki tablosu 10" = 200, 20" = 100.
    # Ajanların bir kısmı eski tabloyu kullandı. Biz MP/4.7 değerini üretiyoruz.
    "ATC_ACC_Y_MAX": "yaw ivme: eski wiki tablosu ile MP/4.7 formülü çelişiyor",
    "ATC_ACCEL_Y_MAX": "yaw ivme: eski wiki tablosu ile MP/4.7 formülü çelişiyor",
}
# Eşdeğer değerler: u-blox alıcı için 1 (otomatik algıla) ve 2 (u-blox) ikisi de doğru çalışır.
EQUIVALENT = {"GPS_TYPE": {1, 2}, "GPS1_TYPE": {1, 2}, "GPS2_TYPE": {1, 2}, "GPS_TYPE2": {1, 2}}

# Modellemediğimiz donanım veya bilgisi parçada olmayan (karta özel / uçuş logu gerektiren) parametreler
OUT_OF_SCOPE_PREFIX = ("MNT", "GRIP", "SPRAY", "CAM")
OUT_OF_SCOPE = {
    "BRD_ALT_CONFIG": "karta özel pin düzeni (hwdef) — kart şablonunda yok",
    "BATT_I2C_BUS": "kart varsayılanı (hwdef)",
    "CAN_P1_BITRATE": "varsayılan 1 Mbps; yalnız ESC yeniden yapılandırılınca gerekir",
    "INS_HNTCH_FREQ": "hover RPM'i / FFT logu gerektirir",
    "INS_HNTCH_BW": "hover RPM'i / FFT logu gerektirir",
    "SERVO_BLH_AUTO": "kart varsayılanı (hwdef) — çift yönlü DShot için zorunlu değil",
}
# Gimbal/gripper/ilaçlama çıkışları (motor dışı SERVOn) — bu parçaları modellemiyoruz
NON_MOTOR_SERVO_CASES = {"tarot650_quadx_durandal_motors_on_5_8": {"SERVO1_FUNCTION", "SERVO2_FUNCTION", "SERVO3_FUNCTION"},
                         "ag_sprayer_hexa_x9plus_14s_cubeorangeplus_here4": {"SERVO9_FUNCTION", "SERVO10_FUNCTION"}}


def _gen(comps, opts, fw):
    return rules.generate(comps, opts, fw)


@pytest.fixture(scope="module")
def results():
    return {c["id"]: evaluate(c, _gen) for c in CASES}


def _ids():
    return [c["id"] for c in CASES]


def test_cases_loaded():
    assert len(CASES) >= 20, "bağımsız referans vakaları yüklenemedi"
    for c in CASES:
        for name, e in (c.get("expected_params") or {}).items():
            assert e.get("source"), f"{c['id']}: {name} kaynaksız"


@pytest.mark.parametrize("cid", _ids())
def test_builds_without_errors(results, cid):
    r = results[cid]
    assert not r["result"]["errors"], r["result"]["errors"]
    assert not r["skipped"], f"adaptör çeviremedi: {r['skipped']}"


@pytest.mark.parametrize("cid", _ids())
def test_expected_values(results, cid):
    r = results[cid]
    case = next(c for c in CASES if c["id"] == cid)
    got = {p["name"]: p["value"] for p in r["result"]["params"]}
    bad = {}
    for name, msg in r["wrong"].items():
        if name in DISPUTED:
            continue
        if name in EQUIVALENT and int(got[name]) in EQUIVALENT[name] and \
                int(case["expected_params"][name].get("value", -1)) in EQUIVALENT[name]:
            continue
        bad[name] = msg
    assert not bad, bad


@pytest.mark.parametrize("cid", _ids())
def test_forbidden_values(results, cid):
    assert not results[cid]["forbidden"], results[cid]["forbidden"]


@pytest.mark.parametrize("cid", _ids())
def test_coverage(results, cid):
    skip = NON_MOTOR_SERVO_CASES.get(cid, set())
    missing = [n for n in results[cid]["missing"]
               if n not in OUT_OF_SCOPE and not n.startswith(OUT_OF_SCOPE_PREFIX) and n not in skip]
    assert not missing, f"üretilmeyen beklenen parametreler: {missing}"


def test_overall_agreement(results):
    ok = sum(len(r["ok"]) for r in results.values())
    total = ok + sum(len(r["wrong"]) + len(r["missing"]) for r in results.values())
    assert ok / total >= 0.95, f"uyum %{100 * ok / total:.1f}"


def test_check_helper():
    assert check({"value": 5}, 5.0) is None
    assert check({"min": 1, "max": 2}, 3) is not None
    assert check({"bits_set": [0, 2]}, 5) is None
    assert check({"bits_set": [1]}, 5) is not None
    assert check({"value": 1}, None) == "üretilmedi"
