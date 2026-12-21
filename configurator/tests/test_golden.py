"""Independent reference cases (tests/golden/*.yaml) — compares the output of the rule engine with the expected parameters that
agents who never saw the code derived from the ArduPilot documentation. Details: tests/golden/README.md"""
import pytest

from app import rules
from golden_adapter import check, evaluate, load_cases

CASES = load_cases()

# Values where the sources contradict each other (documented, the test is not strict):
DISPUTED = {
    # 4.7 wiki and Mission Planner: 10" = 270 deg/s/s (360 - 9·dia); old wiki table 10" = 200, 20" = 100.
    # Some of the agents used the old table. We generate the MP/4.7 value.
    "ATC_ACC_Y_MAX": "yaw acceleration: the old wiki table and the MP/4.7 formula disagree",
    "ATC_ACCEL_Y_MAX": "yaw acceleration: the old wiki table and the MP/4.7 formula disagree",
}
# Equivalent values: for a u-blox receiver both 1 (auto-detect) and 2 (u-blox) work correctly.
EQUIVALENT = {"GPS_TYPE": {1, 2}, "GPS1_TYPE": {1, 2}, "GPS2_TYPE": {1, 2}, "GPS_TYPE2": {1, 2}}

# Hardware we do not model, or parameters whose information is not in the part (board specific / needs a flight log)
OUT_OF_SCOPE_PREFIX = ("MNT", "GRIP", "SPRAY", "CAM")
OUT_OF_SCOPE = {
    "BRD_ALT_CONFIG": "board-specific pin layout (hwdef) — not in the board template",
    "BATT_I2C_BUS": "board default (hwdef)",
    "CAN_P1_BITRATE": "default 1 Mbps; only needed when the ESC is reconfigured",
    "INS_HNTCH_FREQ": "needs the hover RPM / an FFT log",
    "INS_HNTCH_BW": "needs the hover RPM / an FFT log",
    "SERVO_BLH_AUTO": "board default (hwdef) — not required for bidirectional DShot",
}
# Gimbal/gripper/sprayer outputs (SERVOn other than motors) — we do not model these parts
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
    assert len(CASES) >= 20, "the independent reference cases could not be loaded"
    for c in CASES:
        for name, e in (c.get("expected_params") or {}).items():
            assert e.get("source"), f"{c['id']}: {name} has no source"


@pytest.mark.parametrize("cid", _ids())
def test_builds_without_errors(results, cid):
    r = results[cid]
    assert not r["result"]["errors"], r["result"]["errors"]
    assert not r["skipped"], f"the adapter could not translate: {r['skipped']}"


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
    assert not missing, f"expected parameters not generated: {missing}"


def test_overall_agreement(results):
    ok = sum(len(r["ok"]) for r in results.values())
    total = ok + sum(len(r["wrong"]) + len(r["missing"]) for r in results.values())
    assert ok / total >= 0.95, f"uyum %{100 * ok / total:.1f}"


def test_check_helper():
    assert check({"value": 5}, 5.0) is None
    assert check({"min": 1, "max": 2}, 3) is not None
    assert check({"bits_set": [0, 2]}, 5) is None
    assert check({"bits_set": [1]}, 5) is not None
    assert check({"value": 1}, None) == "not generated"
