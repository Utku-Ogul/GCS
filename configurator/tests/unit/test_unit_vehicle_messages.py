"""Vehicle._handle and the values derived from it: who is the vehicle, is it armed, is it still there."""
import math
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app.link import SOURCE_COMPONENT
from app import link, vehicle as vmod
from app.vehicle import VehicleError, clean_text, packet_signed, same_value, signing_timestamp
from test_unit_vehicle_rig import ARMED, F32, I32, M, Autopilot, Conn, bench, fw, hb, pv, text, wire  # noqa: F401

AP = M.MAV_AUTOPILOT_ARDUPILOTMEGA


@pytest.fixture
def fresh(bench):  # noqa: F811
    """A vehicle object with an open link that has not heard anything yet."""
    v = bench.v = vmod.Vehicle()
    v._cv, v.conn = bench, Conn(Autopilot(bench, {}))
    return v


# ------------------------------------------------------------------ clean_text
@pytest.mark.parametrize("raw,want", [
    ("PreArm: ok", "PreArm: ok"),
    (b"PreArm: ok", "PreArm: ok"),
    (bytearray(b"abc\x00\x00"), "abc"),
    ("abc\x00\x00", "abc"),
    ("a\x00b", "a b"),                       # inside the text: a space, never a NUL in the browser
    ("a\r\nb", "a  b"),
    ("\ta\x1b[31mb\x7f", "a [31mb"),         # terminal escape sequences lose the escape character
    ("  x  ", "x"),
    ("", ""),
    (b"", ""),
    ("\x00" * 50, ""),
    (b"\xff\xfe", "\ufffd\ufffd"),
    ("\u00e7\u011f\u00fc 100 %".encode(), "\u00e7\u011f\u00fc 100 %"),
    ("\u00fc".encode()[:1], "\ufffd"),            # cut in the middle of a character by the 50 byte limit
    (None, "None"),
    (42, "42"),
])
def test_clean_text(raw, want):
    assert clean_text(raw) == want


@pytest.mark.parametrize("code", [*range(32), 127])
def test_clean_text_leaves_no_control_character(code):
    assert clean_text(f"a{chr(code)}b") == "a b"


# ------------------------------------------------------------------ first heartbeat
def test_first_autopilot_heartbeat_sets_the_target(fresh, bench):
    assert not fresh.connected and fresh.link_age() is None
    fresh._handle(hb(sysid=7, comp=1, mav_type=M.MAV_TYPE_HEXAROTOR))
    assert (fresh.target_system, fresh.target_component, fresh.vehicle_type) == (7, 1, M.MAV_TYPE_HEXAROTOR)
    assert fresh.connected and fresh.last_heartbeat == bench.now and fresh.armed is False


@pytest.mark.parametrize("mav_type,autopilot,comp", [
    (M.MAV_TYPE_GCS, M.MAV_AUTOPILOT_INVALID, SOURCE_COMPONENT),
    (M.MAV_TYPE_GIMBAL, M.MAV_AUTOPILOT_INVALID, M.MAV_COMP_ID_GIMBAL),
    (M.MAV_TYPE_ADSB, M.MAV_AUTOPILOT_INVALID, M.MAV_COMP_ID_ADSB),
    (M.MAV_TYPE_ONBOARD_CONTROLLER, M.MAV_AUTOPILOT_INVALID, M.MAV_COMP_ID_ONBOARD_COMPUTER),
    (M.MAV_TYPE_CAMERA, M.MAV_AUTOPILOT_INVALID, M.MAV_COMP_ID_CAMERA),
    (M.MAV_TYPE_BATTERY, M.MAV_AUTOPILOT_INVALID, M.MAV_COMP_ID_BATTERY),
    (M.MAV_TYPE_QUADROTOR, M.MAV_AUTOPILOT_PX4, 1),
    (M.MAV_TYPE_QUADROTOR, M.MAV_AUTOPILOT_GENERIC, 1),
])
def test_other_components_are_never_the_vehicle(fresh, mav_type, autopilot, comp):
    fresh._handle(hb(True, 1, comp, mav_type, autopilot))
    assert fresh.target_system == 0 and not fresh.connected and fresh.armed is False and fresh.vehicle_type is None


@pytest.mark.parametrize("mav_type,comp", [(M.MAV_TYPE_GIMBAL, M.MAV_COMP_ID_GIMBAL), (M.MAV_TYPE_ADSB, M.MAV_COMP_ID_ADSB),
                                           (M.MAV_TYPE_ONBOARD_CONTROLLER, 191), (M.MAV_TYPE_GCS, SOURCE_COMPONENT)])
def test_component_of_the_same_system_changes_nothing(bench, mav_type, comp):  # noqa: F811
    """A gimbal on a flying vehicle is never armed: its heartbeat must not make the vehicle look disarmed or alive."""
    v, _ap = bench.vehicle(armed=True)
    v.last_heartbeat = bench.now - 4
    v._handle(hb(False, 1, comp, mav_type, M.MAV_AUTOPILOT_INVALID))
    assert v.armed is True and v.target_component == 1 and v.vehicle_type == M.MAV_TYPE_QUADROTOR
    assert v.link_age() == 4.0


@pytest.mark.parametrize("mav_type,comp", [(M.MAV_TYPE_GIMBAL, M.MAV_COMP_ID_GIMBAL), (M.MAV_TYPE_ONBOARD_CONTROLLER, 191)])
def test_component_claiming_ardupilot_does_not_disarm_the_vehicle(bench, mav_type, comp):  # noqa: F811
    v, _ap = bench.vehicle(armed=True)
    v._handle(hb(False, 1, comp, mav_type, AP))
    assert v.armed is True and v.target_component == 1


def test_heartbeat_of_another_vehicle_changes_nothing(bench):  # noqa: F811
    v, _ap = bench.vehicle(armed=False)
    v.last_heartbeat = bench.now - 3
    v._handle(hb(True, sysid=2, mav_type=M.MAV_TYPE_FIXED_WING))
    assert (v.target_system, v.armed, v.kind, v.link_age()) == (1, False, "copter", 3.0)


# ------------------------------------------------------------------ armed
def test_armed_flag_and_time(fresh, bench):
    fresh._handle(hb(False))
    assert fresh.armed is False and fresh.armed_since == 0.0
    bench.advance(10)
    fresh._handle(hb(True))
    t = bench.now
    assert fresh.armed is True and fresh.armed_since == t
    bench.advance(30)
    fresh._handle(hb(True))
    assert fresh.armed_since == t, "the time of arming must not move while the vehicle stays armed"
    fresh._handle(hb(False))
    assert fresh.armed is False
    bench.advance(5)
    fresh._handle(hb(True))
    assert fresh.armed_since == bench.now


@pytest.mark.parametrize("base", [b for b in range(256) if bin(b).count("1") == 1] + [0, 127, 128, 129, 209, 255])
def test_armed_is_exactly_bit_128(fresh, base):
    """MAV_MODE_FLAG_SAFETY_ARMED = 128; the other flags (stabilize, guided, HIL...) say nothing about the motors."""
    fresh._handle(hb(base=base))
    assert fresh.armed is (base >= 128)


# ------------------------------------------------------------------ stale heartbeat
@pytest.mark.parametrize("age,connected", [(0, True), (1, True), (4.99, True), (5.0, False), (5.01, False), (3600, False)])
def test_link_is_lost_after_five_seconds(fresh, bench, age, connected):
    fresh._handle(hb())
    bench.advance(age)
    assert fresh.connected is connected
    assert fresh.link_age() == pytest.approx(age, abs=0.01)
    assert fresh.status()["connected"] is connected and fresh.status()["link_open"] is True


def test_only_the_heartbeat_proves_the_vehicle_is_alive(fresh, bench):
    fresh._handle(hb())
    bench.advance(6)
    fresh._handle(text("still talking"))
    fresh._handle(pv("A", 1))
    assert not fresh.connected
    fresh._handle(hb())
    assert fresh.connected


def test_closed_link_is_not_connected(fresh):
    fresh._handle(hb())
    fresh.conn = None
    assert fresh.connected is False and fresh.status()["link_open"] is False


def test_wall_clock_jump_does_not_matter(fresh, bench):
    fresh._handle(hb())
    bench.time.time = lambda: 0.0
    assert fresh.connected
    bench.time.time = lambda: 4e9
    assert fresh.connected


def test_armed_state_survives_a_lost_link(fresh, bench):
    """After a link loss the last known state stays "armed": the vehicle may still be flying."""
    fresh._handle(hb(True))
    bench.advance(60)
    assert not fresh.connected and fresh.armed is True


# ------------------------------------------------------------------ other ground stations
def test_other_ground_stations(fresh, bench):
    gcs = dict(mav_type=M.MAV_TYPE_GCS, autopilot=M.MAV_AUTOPILOT_INVALID, comp=SOURCE_COMPONENT)
    fresh._handle(hb(sysid=vmod.SOURCE_SYSTEM, **gcs))
    assert fresh.other_gcs_ids() == [], "our own heartbeat is not another ground station"
    fresh._handle(hb(sysid=255, **gcs))
    bench.advance(4)
    fresh._handle(hb(sysid=200, **gcs))
    assert fresh.other_gcs_ids() == [200, 255]
    bench.advance(5.99)
    assert fresh.other_gcs_ids() == [200, 255]
    bench.advance(0.01)
    assert fresh.other_gcs_ids() == [200]
    bench.advance(10)
    assert fresh.other_gcs_ids() == []


# ------------------------------------------------------------------ messages of other systems
@pytest.mark.parametrize("msg", [pv("FS_GCS_ENABLE", 0.0, sysid=2), text("ArduPlane V4.5.0", sysid=2), fw(4, 5, 0, sysid=2)])
def test_messages_of_another_system_are_ignored(bench, msg):  # noqa: F811
    v, _ap = bench.vehicle({"FS_GCS_ENABLE": 1})
    seen, before = [], v.status()
    v.hooks.append(seen.append)
    v._handle(msg)
    assert v.status() == before and v.params == {"FS_GCS_ENABLE": 1.0} and seen == []


def test_nothing_is_stored_before_the_vehicle_is_known(fresh):
    fresh._handle(pv("A", 1))
    fresh._handle(text("ArduCopter V4.6.0"))
    assert fresh.params == {} and fresh.statustext == [] and fresh.fw_version is None


def test_parameters_of_another_component_are_ignored(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1, "B": 2})
    v._handle(pv("A", 99, count=40, index=7, comp=M.MAV_COMP_ID_GIMBAL))
    assert v.params == {"A": 1.0, "B": 2.0} and v.param_count == 2


def test_unknown_component_is_accepted(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    v.target_component = 0
    v._handle(pv("A", 5, count=1))
    assert v.params == {"A": 5.0}


def test_second_autopilot_component_does_not_take_over(bench):  # noqa: F811
    v, _ap = bench.vehicle(armed=True)
    v._handle(hb(False, comp=2))
    assert v.armed is True and v.target_component == 1


def test_status_text_of_other_components_is_shown(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    v._handle(text("Gimbal: motor hot", comp=M.MAV_COMP_ID_GIMBAL))
    assert v.statustext == ["Gimbal: motor hot"]


def test_version_of_another_component_is_ignored(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    v._handle(fw(4, 7, 3))
    v._handle(fw(1, 2, 3, comp=M.MAV_COMP_ID_ONBOARD_COMPUTER))
    assert v.fw_version == "4.7.3"


def test_other_messages_with_the_id_of_a_radio_are_ignored(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    seen = []
    v.hooks.append(seen.append)
    v._handle(wire(M.MAVLink_attitude_message(1, 0, 0, 0, 0, 0, 0), sysid=ord("3"), comp=ord("D")))
    v._handle(wire(M.MAVLink_radio_status_message(120, 110, 100, 30, 30, 0, 0), sysid=2, comp=1))
    assert seen == []


def test_radio_status_of_a_sik_radio_reaches_the_hooks(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    seen = []
    v.hooks.append(lambda m: seen.append(m.get_type()))
    v._handle(wire(M.MAVLink_radio_status_message(120, 110, 100, 30, 30, 0, 0), sysid=ord("3"), comp=ord("D")))
    assert seen == ["RADIO_STATUS"]


# ------------------------------------------------------------------ PARAM_VALUE
def test_param_value_is_stored(fresh):
    fresh._handle(hb())
    fresh._handle(pv("WPNAV_SPEED", 750.5, F32, 900, 17))
    assert fresh.params == {"WPNAV_SPEED": 750.5} and fresh.param_types == {"WPNAV_SPEED": F32}
    assert fresh.param_count == 900 and fresh.param_indexes == {17}


def test_param_index_65535_is_an_answer_and_not_a_list_entry(fresh):
    fresh._handle(hb())
    fresh._handle(pv("A", 1, count=900, index=65535))
    assert fresh.params == {"A": 1.0} and fresh.param_indexes == set() and fresh.param_seq["A"] == 1


def test_param_name_with_all_sixteen_characters(fresh):
    fresh._handle(hb())
    fresh._handle(pv("ABCDEFGHIJKLMNOP", 1))
    assert list(fresh.params) == ["ABCDEFGHIJKLMNOP"]


def test_param_sequence_counts_repeated_equal_values(fresh):
    """set_param recognises the answer by the counter: an unchanged value must count as well."""
    fresh._handle(hb())
    seen = []
    for _i in range(3):
        fresh._handle(pv("A", 1))
        seen.append(fresh.param_seq["A"])
    fresh._handle(pv("B", 1))
    assert seen == sorted(set(seen)) and fresh.param_seq["B"] > seen[-1] and fresh.param_seq["A"] == seen[-1]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_not_finite_parameter_from_the_vehicle(fresh, value):
    fresh._handle(hb())
    fresh._handle(pv("A", value))
    assert str(fresh.params["A"]) == str(value)


# ------------------------------------------------------------------ firmware version
@pytest.mark.parametrize("parts,want", [((4, 7, 3), "4.7.3"), ((4, 6, 0), "4.6.0"), ((10, 20, 255), "10.20.255"), ((4, 5, 7), "4.5.7")])
def test_version_from_autopilot_version(fresh, parts, want):
    fresh._handle(hb())
    fresh._handle(fw(*parts))
    assert fresh.fw_version == want


@pytest.mark.parametrize("line,want", [
    ("ArduCopter V4.5.7 (2a3dc4b7)", "4.5.7"), ("ArduPlane V4.6.0", "4.6.0"), ("ArduPlane V4.6.0-beta1 (abc)", "4.6.0-beta1"),
    ("ArduRover V4.5.0", None), ("Frame: ArduCopter V4.5", None), ("ArduCopter", None), ("ChibiOS: 6a85082c", None)])
def test_version_from_the_boot_text(fresh, line, want):
    fresh._handle(hb())
    fresh._handle(text(line))
    assert fresh.fw_version == want


def test_autopilot_version_wins_over_text(fresh):
    fresh._handle(hb())
    fresh._handle(text("ArduCopter V4.5.1"))
    fresh._handle(fw(4, 6, 2))
    assert fresh.fw_version == "4.6.2"
    fresh._handle(text("ArduCopter V4.5.1"))
    assert fresh.fw_version == "4.6.2"


@pytest.mark.parametrize("mav_type,kind", [
    *[(t, "plane") for t in (1, 19, 20, 21, 22, 23, 24)],       # fixed wing; VTOL: duo/quad tailsitter, tiltrotor, fixed rotor, tailsitter, tiltwing
    *[(t, "copter") for t in (2, 3, 4, 13, 14, 15, 29, 35)],     # quad, coaxial, helicopter, hexa, octo, tri, dodeca, deca
])
def test_kind_of_vehicle(fresh, mav_type, kind):
    fresh._handle(hb(mav_type=mav_type))
    assert fresh.kind == kind
    assert fresh.status()["autopilot"] == {"plane": "ArduPlane", "copter": "ArduCopter"}[kind]


# ------------------------------------------------------------------ STATUSTEXT, hooks
def test_statustext_keeps_the_newest_hundred(fresh):
    fresh._handle(hb())
    for i in range(130):
        fresh._handle(text(f"m{i}"))
    assert fresh.statustext == [f"m{i}" for i in range(30, 130)]
    assert fresh.status()["messages"] == [f"m{i}" for i in range(115, 130)]


def test_broken_hook_does_not_stop_the_others(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    seen = []
    v.hooks += [lambda m: 1 / 0, lambda m: seen.append(m.get_type())]
    v._handle(hb(True))
    v._handle(text("x"))
    assert seen == ["HEARTBEAT", "STATUSTEXT"] and v.armed is True


def test_hooks_see_the_state_after_the_message(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    seen = []
    v.hooks.append(lambda m: seen.append(v.armed))
    v._handle(hb(True))
    v._handle(hb(False))
    assert seen == [True, False]


def test_handle_wakes_a_waiting_thread():
    """With the real condition variable: a request waiting for an answer continues at once."""
    v = vmod.Vehicle()
    waiting, result = threading.Event(), []

    def predicate():
        waiting.set()
        return v.target_system == 5
    t = threading.Thread(target=lambda: result.append(v._wait(predicate, 10)), daemon=True)
    t.start()
    assert waiting.wait(5)
    v._handle(hb(sysid=5))
    t.join(2)
    assert result == [True] and not t.is_alive()


@pytest.mark.parametrize("answer", [True, False])
def test_wait_without_time_checks_once(bench, answer):  # noqa: F811
    v, _ap = bench.vehicle()
    assert v._wait(lambda: answer, 0) is answer
    assert v._wait(lambda: answer, -1) is answer


def test_second_copy_of_this_program_is_noticed(fresh):
    """It has the same system ID; ArduPilot passes its heartbeat on because the component ID differs from computer to computer."""
    gcs = dict(mav_type=M.MAV_TYPE_GCS, autopilot=M.MAV_AUTOPILOT_INVALID, sysid=vmod.SOURCE_SYSTEM)
    fresh._handle(hb(comp=SOURCE_COMPONENT, **gcs))
    assert fresh.other_gcs_ids() == []
    fresh._handle(hb(comp=25 if SOURCE_COMPONENT != 25 else 26, **gcs))
    assert fresh.other_gcs_ids() == [vmod.SOURCE_SYSTEM]


def test_component_id_is_private_and_stays_the_same():
    assert SOURCE_COMPONENT in range(25, 100) and SOURCE_COMPONENT != M.MAV_COMP_ID_TELEMETRY_RADIO
    code = "from app.link import SOURCE_COMPONENT; print(SOURCE_COMPONENT)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", cwd=Path(vmod.__file__).parent.parent, timeout=60)
    assert out.stdout.strip() == str(SOURCE_COMPONENT), "the routing table of the vehicle would fill up with a new one at every start"


def test_a_network_address_that_python_made_up_is_not_used(monkeypatch, tmp_path):
    known, unknown = tmp_path / "id", tmp_path / "missing"
    known.write_text("abc123\n", encoding="ascii")
    monkeypatch.setattr(link.platform, "node", lambda: "field")
    monkeypatch.setattr(link.uuid, "getnode", lambda: 0x02_11_22_33_44_55)
    assert link._computer(known) == f"{0x02_11_22_33_44_55} field"
    for made_up in (0x01_00_00_00_00_01, 0xFF_12_34_56_78_9A):
        monkeypatch.setattr(link.uuid, "getnode", lambda n=made_up: n)
        assert link._computer(known) == "abc123 field" and link._computer(unknown) == " field"


def test_second_vehicle_on_the_link_is_reported_and_not_mixed_in(fresh, bench):
    fresh._handle(hb(sysid=1))
    fresh._handle(hb(True, sysid=2, mav_type=M.MAV_TYPE_FIXED_WING))
    fresh._handle(hb(sysid=1, comp=154, mav_type=M.MAV_TYPE_GIMBAL))
    fresh._handle(hb(sysid=9, mav_type=M.MAV_TYPE_ADSB))
    assert fresh.target_system == 1 and not fresh.armed and fresh.other_vehicle_ids() == [2]
    bench.advance(10)
    assert fresh.other_vehicle_ids() == []


# ------------------------------------------------------------------ status, reset, _require
def test_status_fields(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1, "B": 2}, armed=True)
    st = v.status()
    assert {k: st[k] for k in ("url", "link_open", "connected", "armed", "system_id", "firmware", "metadata_version", "param_count",
                               "params_received", "params_loading")} == {
        "url": "test:", "link_open": True, "connected": True, "armed": True, "system_id": 1, "firmware": "4.7.0",
        "metadata_version": "4.7", "param_count": 2, "params_received": 2, "params_loading": False}
    v.fw_version = None
    assert v.status()["metadata_version"] is None


def test_reset_state_forgets_everything_about_the_old_vehicle(bench):  # noqa: F811
    v, _ap = bench.vehicle({"A": 1}, armed=True)
    v._handle(text("x"))
    v._handle(hb(sysid=255, mav_type=M.MAV_TYPE_GCS, autopilot=M.MAV_AUTOPILOT_INVALID))
    v.signing_active = v.signing_key_stored = v.vehicle_signed = v.params_loading = True
    v.signing_label = "old"
    v.reset_state()
    blank = vmod.Vehicle()
    names = ("target_system", "target_component", "last_heartbeat", "armed", "armed_since", "vehicle_type", "fw_version", "params",
             "param_types", "param_indexes", "param_count", "params_loading", "param_seq", "statustext", "other_gcs", "other_vehicles", "signing_active",
             "vehicle_signed", "signing_key_stored", "signing_label")
    assert {n: getattr(v, n) for n in names} == {n: getattr(blank, n) for n in names}


@pytest.mark.parametrize("connected,armed,allow,error", [
    (False, False, False, "not connected"), (False, True, True, "not connected"), (True, True, False, "ARMED"),
    (True, True, True, None), (True, False, False, None)])
def test_require(bench, connected, armed, allow, error):  # noqa: F811
    v, _ap = bench.vehicle(armed=armed)
    v.last_heartbeat = bench.now - (0 if connected else 5)
    if error:
        with pytest.raises(VehicleError, match=error):
            v._require(allow)
    else:
        assert v._require(allow) is None and v.connected


# ------------------------------------------------------------------ reboot
def test_reboot_command_and_state(bench):  # noqa: F811
    """MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN = 246, param1 = 1: reboot the autopilot. Param6 = 20190226 would force it while armed."""
    v, ap = bench.vehicle({"A": 1})
    v.reboot()
    assert ap.sent == [("command_long_send", (1, 1, 246, 0, 1, 0, 0, 0, 0, 0, 0))]
    assert not v.connected and v.params == {} and v.param_count == 0
    v._handle(hb())
    assert v.connected


@pytest.mark.parametrize("armed,age", [(True, 0), (False, 5), (True, 5)])
def test_reboot_refused(bench, armed, age):  # noqa: F811
    v, ap = bench.vehicle({"A": 1}, armed=armed)
    v.last_heartbeat = bench.now - age
    with pytest.raises(VehicleError):
        v.reboot()
    assert ap.sent == [] and v.params == {"A": 1.0}


def test_reboot_hooks(bench):  # noqa: F811
    """Others forget what a restart makes untrue. A broken hook must not stop the rest."""
    v, ap = bench.vehicle({"A": 1})
    calls = []
    v.reboot_hooks += [lambda: 1 / 0, lambda: calls.append((len(ap.sent), v.connected, dict(v.params)))]
    v.reboot()
    assert calls == [(1, False, {})] and [f.__name__ for f, _a in bench.started] == ["_read_after_reboot"]


def test_reboot_hooks_are_not_called_when_refused(bench):  # noqa: F811
    v, _ap = bench.vehicle(armed=True)
    calls = []
    v.reboot_hooks.append(lambda: calls.append(1))
    with pytest.raises(VehicleError):
        v.reboot()
    assert calls == [] and bench.started == []


def test_parameters_are_read_again_after_the_reboot(bench):  # noqa: F811
    v, ap = bench.vehicle({"A": 1, "B": 2})
    v.reboot()
    ap.sent.clear()
    bench.time.sleep = lambda dt: (bench.advance(dt), bench.now > 1010 and v._handle(hb()))      # back after about 10 s
    v._read_after_reboot(v.conn)
    assert v.params == {"A": 1.0, "B": 2.0} and ap.names("param_request_list_send") == [(1, 1)]


def test_reading_after_the_reboot_ends(bench):  # noqa: F811
    v, ap = bench.vehicle({"A": 1})
    v.reboot()
    ap.sent.clear()
    t = bench.now
    v._read_after_reboot(v.conn)                            # the vehicle never comes back
    assert ap.sent == [] and 90 <= bench.now - t < 95
    t = bench.now
    v._read_after_reboot(object())                          # another connection meanwhile
    assert bench.now == t


def test_nothing_can_be_written_between_reboot_and_the_next_heartbeat(bench):  # noqa: F811
    v, ap = bench.vehicle({"A": 1})
    v.reboot()
    ap.sent.clear()
    for call in (v.reboot, v.fetch_params, lambda: v.start_write([{"name": "A", "value": 2}])):
        with pytest.raises(VehicleError, match="not connected"):
            call()
    assert ap.sent == [] and v.jobs == {}


# ------------------------------------------------------------------ version request
def test_request_version(bench):  # noqa: F811
    v, ap = bench.vehicle()
    v.fw_version = None
    bench.inbox.append(fw(4, 6, 1))
    v._request_version()
    assert ap.sent == [("command_long_send", (1, 1, M.MAV_CMD_REQUEST_MESSAGE, 0, 148, 0, 0, 0, 0, 0, 0)), ("param_request_read_send", (1, 1, b"Q_ENABLE", -1))]
    assert v.fw_version == "4.6.1" and bench.now < 1001


def test_request_version_gives_up_after_three_seconds(bench):  # noqa: F811
    v, _ap = bench.vehicle()
    v.fw_version, t = None, bench.now
    v._request_version()
    assert v.fw_version is None and bench.now - t == pytest.approx(3)


# ------------------------------------------------------------------ same_value
@pytest.mark.parametrize("a,b,same", [
    (0.1, 0.10000000149011612, True),             # 0.1 as float32
    (0.1, 0.1001, False), (0, 0, True), (0.0, -0.0, True), (1, -1, False), (1, 2, False), (0, 1, False), (0, 0.001, False),
    (0.135, 0.13500000536441803, True), (0.0036, 0.0035, False), (5000, 5001, False), (65535, 65534, False), (-1, -1, True),
    (3.3e38, 3.3e38, True), (1e-3, 1.1e-3, False), (120.0, 12.0, False),
    (math.nan, math.nan, False), (math.nan, 1, False), (1, math.nan, False), (math.inf, 1, False),
    (1, math.inf, False), (math.inf, math.inf, False), (0, 1e39, False), (-1e39, 1e39, False), (120.00001, 120.0, True), (120.5, 120.0, False),
])
def test_same_value(a, b, same):
    assert same_value(a, b) is same


@pytest.mark.parametrize("bit", range(20))
def test_same_value_sees_every_low_bit(bit):
    assert not same_value(0, 1 << bit) and not same_value((1 << 19) | (1 << bit) if bit != 19 else 0, 1 << 19)


@pytest.mark.parametrize("a,b", [(1 << 20, (1 << 20) | 1), (1 << 23, (1 << 23) | 4), (2753036, 2753035)])
def test_same_value_sees_a_changed_bit_in_a_large_mask(a, b):
    assert not same_value(a, b)


# ------------------------------------------------------------------ small signing helpers
@pytest.mark.parametrize("now,want", [
    (1420070400, 0), (1420070401, 100_000), (1420070400.00001, 1), (1420070400 + 86400, 8_640_000_000),
    (0, 0), (1420070399, 0)])                       # a computer without a clock (1970) must not give a negative number
def test_signing_timestamp_unit_is_ten_microseconds(bench, now, want):  # noqa: F811
    bench.time.time = lambda: now
    assert signing_timestamp() == pytest.approx(want, abs=1) and signing_timestamp() >= 0


def test_signing_timestamp_fits_the_48_bit_field():
    assert 0 < signing_timestamp() < 2 ** 48


class _Raw:
    def __init__(self, buf=None, signed=None):
        if buf is not None:
            self._msgbuf = bytearray(buf)
        if signed is not None:
            self._signed = signed


@pytest.mark.parametrize("msg,want", [
    (_Raw(b"\xfd\x09\x01" + bytes(20)), True), (_Raw(b"\xfd\x09\x00" + bytes(20)), False),
    (_Raw(b"\xfd\x09\x03" + bytes(20)), True), (_Raw(b"\xfd\x09\x02" + bytes(20)), False),
    (_Raw(b"\xfe\x09\x01" + bytes(20)), False),     # MAVLink 1: this byte is the sequence number
    (_Raw(b""), False), (_Raw(b"\xfd\x09"), False), (_Raw(), False), (_Raw(b"", True), True), (_Raw(b"", False), False)])
def test_packet_signed(msg, want):
    assert packet_signed(msg) is want


def test_vehicle_signed_follows_the_last_heartbeat(fresh):
    m = hb()
    m._signed = True
    fresh._handle(m)
    assert fresh.vehicle_signed is True
    fresh._handle(hb())
    assert fresh.vehicle_signed is False


assert ARMED == 128 and I32 == 6          # MAVLink common.xml
