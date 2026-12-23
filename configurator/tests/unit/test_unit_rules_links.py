"""GPS, RC receiver, telemetry, companion computer, distance sensor and optical flow: ports, protocols, units."""
import itertools

import pytest

from app import versions
from test_unit_rules_builder import BASE, FC, GPS, VERSIONS, gen, has, ok, values

CAN_GPS = {"interface": "dronecan", "gps_type": 9}


def ports_only(p) -> dict:
    return {k: v for k, v in p.items() if k.endswith("_PROTOCOL") and k.startswith("SERIAL")}


# ---------------------------------------------------------------- GPS
@pytest.mark.parametrize("label,n", [("GPS1", 3), ("GPS2", 4), ("TELEM3", 5), ("gps1", 3)])
@pytest.mark.parametrize("baud", [38, 115, 230])
def test_gps_on_a_serial_port(label, n, baud):
    p = ok(gps=[dict(GPS, port=label, baud=baud)])
    assert p[f"SERIAL{n}_PROTOCOL"] == 5 and p[f"SERIAL{n}_BAUD"] == baud and p["GPS1_TYPE"] == 1
    for empty in range(3, n):
        assert p[f"SERIAL{empty}_PROTOCOL"] == -1            # the default GPS protocol there would hide the receiver


@pytest.mark.parametrize("label", ["TELEM1", "GPS1"])
def test_ports_behind_the_receiver_keep_their_default(label):
    assert "SERIAL4_PROTOCOL" not in ok(gps=[dict(GPS, port=label)])


def test_the_default_of_a_used_port_is_not_touched():
    p = ok(gps=[dict(GPS, port="TELEM3")], telemetry=[{"port": "GPS1"}])
    assert (p["SERIAL3_PROTOCOL"], p["SERIAL4_PROTOCOL"], p["SERIAL5_PROTOCOL"]) == (2, -1, 5)


def test_two_receivers_with_a_gap():
    p = ok(gps=[GPS, dict(GPS, port="TELEM3")])
    assert (p["SERIAL3_PROTOCOL"], p["SERIAL4_PROTOCOL"], p["SERIAL5_PROTOCOL"]) == (5, -1, 5)
    assert p["GPS1_TYPE"] == p["GPS2_TYPE"] == 1 and p["GPS_AUTO_SWITCH"] == 1


@pytest.mark.parametrize("mode", [0, 1, 2, 4])
def test_switching_between_two_receivers(mode):
    assert ok({"gps_auto_switch": mode}, gps=[GPS, dict(GPS, port="GPS2")])["GPS_AUTO_SWITCH"] == mode
    assert "GPS_AUTO_SWITCH" not in ok({"gps_auto_switch": mode})


@pytest.mark.parametrize("v,names", [("4.5", ("GPS_TYPE", "GPS_TYPE2", "GPS_POS1_X", "GPS_POS2_X")),
                                     ("4.6", ("GPS1_TYPE", "GPS2_TYPE", "GPS1_POS_X", "GPS2_POS_X")),
                                     ("4.7", ("GPS1_TYPE", "GPS2_TYPE", "GPS1_POS_X", "GPS2_POS_X"))])
def test_gps_names_per_firmware(v, names):
    p = ok(v=v, gps=[dict(GPS, gps_type=2, pos_x=.1), dict(GPS, port="GPS2", gps_type=5, pos_x=-.2)])
    assert (p[names[0]], p[names[1]], p[names[2]], p[names[3]]) == (2, 5, .1, -.2)


def test_without_gps():
    r = gen(gps=None)
    assert has(r["warnings"], "No GPS") and not r["errors"] and not any(p["name"].startswith("GPS") for p in r["params"])


@pytest.mark.parametrize("compass,warn", [(True, False), (False, True)])
def test_external_compass(compass, warn):
    r = gen(gps=[dict(GPS, compass=compass)])
    assert has(r["warnings"], "No external compass") is warn and ("COMPASS_ENABLE" in values(r)) is compass


@pytest.mark.parametrize("g,auto", [([GPS], 1), ([CAN_GPS], 2), ([dict(GPS, auto_config=0)], 0), ([dict(CAN_GPS, auto_config=1)], 1)])
def test_automatic_configuration(g, auto):
    assert ok(gps=g)["GPS_AUTO_CONFIG"] == auto


@pytest.mark.parametrize("order", [(GPS, CAN_GPS), (CAN_GPS, GPS)])
def test_serial_and_can_receiver_together(order):
    assert ok(gps=list(order))["GPS_AUTO_CONFIG"] == 2


@pytest.mark.parametrize("iface,typ,fine", [("uart", 9, False), ("uart", 22, False), ("uart", 2, True), ("dronecan", 9, True), ("dronecan", 2, False),
                                           ("dronecan", 1, False), ("builtin", 1, True), ("builtin", 9, False)])
def test_type_and_connection_must_fit(iface, typ, fine):
    r = gen(gps=[{"interface": iface, "gps_type": typ, "port": "GPS1"}])
    assert has(r["errors"], "GPS", "DroneCAN") is not fine


def test_builtin_receiver_uses_no_port():
    assert ports_only(ok(gps=[{"interface": "builtin"}], rc_receiver=None)) == {}


PAIRS = [(17, 18, "uart"), (22, 23, "dronecan")]


def pair(a, b, iface, **kw):
    return [{"interface": iface, "port": port, "gps_type": t, "pos_x": x, "pos_y": 0, **kw} for t, port, x in ((a, "GPS1", .3), (b, "GPS2", -.3))]


@pytest.mark.parametrize("a,b,iface", PAIRS + [(b, a, i) for a, b, i in PAIRS])
@pytest.mark.parametrize("compass,yaw", [(True, 3), (False, 2)])
def test_moving_baseline(a, b, iface, compass, yaw):
    p = ok(gps=pair(a, b, iface, compass=compass))
    assert (p["GPS1_TYPE"], p["GPS2_TYPE"]) == (a, b)
    assert p["EK3_SRC1_YAW"] == yaw and p["AHRS_EKF_TYPE"] == 3 and p["EK3_ENABLE"] == 1
    assert (p["GPS1_POS_X"], p["GPS2_POS_X"]) == (.3, -.3)


# ArduPilot (AP_GPS::init) gives the first port with the GPS protocol to receiver 1. The numbers followed the cards: heading wrong by 180°
@pytest.mark.parametrize("first,second,swapped", [("GPS1", "GPS2", False), ("GPS2", "GPS1", True), ("GPS1", "TELEM2", True), ("TELEM2", "GPS1", False),
                                                  ("TELEM1", "TELEM2", False), ("GPS2", "TELEM2", True)])
@pytest.mark.parametrize("a,b", [(17, 18), (18, 17), (1, 2)])
def test_receivers_are_numbered_by_their_port(first, second, swapped, a, b):
    cards = pair(a, b, "uart", rate_ms=200)
    cards[0]["port"], cards[1]["port"], cards[1]["rate_ms"] = first, second, 125
    r = gen(gps=cards, telemetry=[], rc_receiver=None)
    assert not r["errors"], r["errors"]
    p = {x["name"]: x["value"] for x in r["params"]}
    got = [(p[f"GPS{n}_TYPE"], p[f"GPS{n}_POS_X"], p[f"GPS{n}_RATE_MS"]) for n in (1, 2)]
    assert got == ([(b, -.3, 125), (a, .3, 200)] if swapped else [(a, .3, 200), (b, -.3, 125)])
    assert has(r["notes"], "GPS #1: for ArduPilot this is GPS2") is swapped


def test_a_can_receiver_keeps_its_number():
    p = ok(gps=[{"interface": "dronecan", "gps_type": 9, "port": "GPS1", "pos_x": .1}, {"interface": "uart", "port": "GPS1", "gps_type": 2, "pos_x": .2}])
    assert (p["GPS1_TYPE"], p["GPS2_TYPE"], p["GPS1_POS_X"], p["GPS2_POS_X"]) == (9, 2, .1, .2)


@pytest.mark.parametrize("roles", [(17, 17), (18, 18), (17, 2), (18, 1)])
def test_incomplete_moving_baseline_is_refused(roles):
    assert has(gen(gps=pair(*roles, "uart"))["errors"], "one GPS must be BASE (17)")


@pytest.mark.parametrize("roles", [(22, 22), (23, 23), (22, 9)])
def test_incomplete_can_moving_baseline_is_refused(roles):
    assert has(gen(gps=pair(*roles, "dronecan"))["errors"], "one GPS must be BASE (22)")


@pytest.mark.parametrize("missing", ["pos_x", "pos_y"])
@pytest.mark.parametrize("i", [0, 1])
def test_heading_needs_both_antenna_positions(missing, i):
    gps = pair(17, 18, "uart")
    gps[i][missing] = None
    assert has(gen(gps=gps)["errors"], f"#{i + 1}", "antenna position")


@pytest.mark.parametrize("typ", [25, 26])
def test_dual_antenna_receiver_gives_the_heading_alone(typ):
    p = ok(gps=[dict(GPS, gps_type=typ, mb_ofs_x=0.5, mb_ofs_y=-.1)])
    assert (p["EK3_SRC1_YAW"], p["GPS1_MB_TYPE"], p["GPS1_MB_OFS_X"], p["GPS1_MB_OFS_Y"]) == (3, 1, .5, -.1)


@pytest.mark.parametrize("typ", [25, 26])
@pytest.mark.parametrize("ofs", [{}, {"mb_ofs_x": 0.04}, {"mb_ofs_x": 0, "mb_ofs_y": 0, "mb_ofs_z": 0}, {"mb_type": 1}])
def test_dual_antenna_receiver_without_the_distance_of_the_antennas(typ, ofs):
    """AP_GPS_Backend::calculate_moving_base_yaw() refuses less than 5 cm: no heading, no arming."""
    assert has(gen(gps=[dict(GPS, gps_type=typ, **ofs)])["errors"], "main antenna")


def test_dual_antenna_receiver_as_second_gps_and_measured_from_the_first():
    p = ok(gps=[GPS, dict(GPS, port="GPS2", gps_type=25, mb_ofs_y=1)])
    assert p["GPS2_MB_TYPE"] == 1 and "GPS1_MB_TYPE" not in p
    assert ok(gps=[GPS, dict(GPS, port="GPS2", gps_type=25, mb_type=0)])["GPS2_MB_TYPE"] == 0


def test_can_moving_baseline_needs_to_know_which_receiver_is_which():
    """AP_GPS_DroneCAN sorts the receivers by node ID; only GPSn_CAN_OVRIDE fixes the order."""
    def pair(a=None, b=None):
        return [{"interface": "dronecan", "gps_type": t, "pos_x": x, "pos_y": 0, "can_node": n} for t, x, n in ((22, .3, a), (23, -.3, b))]
    for nodes in ((), (30,), (None, 31)):
        r = gen(gps=pair(*nodes))
        assert r["errors"] == [] and has(r["critical"], "node ID of both")
    r = gen(gps=pair(30, 31))
    assert not has(r["critical"], "node ID") and (values(r)["GPS1_CAN_OVRIDE"], values(r)["GPS2_CAN_OVRIDE"]) == (30, 31)
    assert has(gen(gps=pair(30, 30))["errors"], "same node ID")


def test_a_normal_receiver_does_not_change_the_heading_source():
    assert "EK3_SRC1_YAW" not in ok() and "AHRS_EKF_TYPE" not in ok()


def test_three_receivers_are_refused():
    assert has(gen(gps=[GPS] * 3)["errors"], "at most 2")


# ---------------------------------------------------------------- RC receiver
@pytest.mark.parametrize("proto,options,rssi", [("crsf", 0, 3), ("elrs", 0, 3), ("ghst", 0, 3), ("fport", 7, None), ("srxl2", None, None)])
@pytest.mark.parametrize("label,n", [("TELEM2", 2), ("UART9", 9)])
def test_serial_receivers(proto, options, rssi, label, n):
    p = ok(rc_receiver={"protocol": proto, "port": label})
    assert p[f"SERIAL{n}_PROTOCOL"] == 23 and p.get(f"SERIAL{n}_OPTIONS") == options and p.get("RSSI_TYPE") == rssi
    assert f"SERIAL{n}_BAUD" not in p and p["FS_THR_ENABLE"] == 1


@pytest.mark.parametrize("proto", ["sbus", "ibus", "dsm", "ppm"])
def test_receiver_on_the_rcin_pin_uses_no_port(proto):
    p = ok(rc_receiver={"protocol": proto, "connection": "rcin"})
    assert 23 not in ports_only(p).values() and p["FS_THR_ENABLE"] == 1


@pytest.mark.parametrize("proto", ["sbus", "ibus", "dsm"])
def test_pulse_receivers_on_a_uart(proto):
    assert ok(rc_receiver={"protocol": proto, "connection": "uart", "port_rcin": "TELEM3"})["SERIAL5_PROTOCOL"] == 23


def test_ppm_is_never_given_a_uart():
    """A PPM sum signal is no serial data. An older build may still hold connection=uart: the port stays free and the user is told."""
    r = gen(rc_receiver={"protocol": "ppm", "connection": "uart", "port_rcin": "TELEM2"})
    assert not r["errors"] and has(r["notes"], "PPM", "RCIN") and 23 not in ports_only(values(r)).values()


@pytest.mark.parametrize("fast,bits", [(True, 512 | 8192), (False, 512)])
def test_elrs_options_keep_the_default_bit(fast, bits):
    r = gen(rc_receiver={"protocol": "elrs", "port": "TELEM2", "elrs_420k": fast})
    p = next(x for x in r["params"] if x["name"] == "RC_OPTIONS")
    assert p["value"] == 32 | bits and p["bits"] == bits
    assert "RC_OPTIONS" not in ok(rc_receiver={"protocol": "crsf", "port": "TELEM2"})


def test_elrs_over_mavlink():
    r = gen(rc_receiver={"protocol": "elrs_mavlink", "port": "TELEM1"})
    p = values(r)
    assert (p["SERIAL1_PROTOCOL"], p["SERIAL1_BAUD"], p["RSSI_TYPE"], p["FS_THR_ENABLE"]) == (2, 460, 5, 1) and has(r["warnings"], "test the RC failsafe")


@pytest.mark.parametrize("rc", [None, [], {"protocol": "none"}])
def test_no_receiver_is_critical_but_not_blocking(rc):
    r = gen(rc_receiver=rc)
    assert has(r["critical"], "RC receiver: none") and not r["errors"] and "FS_THR_ENABLE" not in values(r)


@pytest.mark.parametrize("action", [0, 1, 3, 4, 5, 7])
def test_rc_loss_action(action):
    p = ok(rc_receiver=dict(BASE["rc_receiver"], fs_action=action, fs_thr_value=950, fs_timeout=1.5, fs_options=[0, 3]))
    assert (p["FS_THR_ENABLE"], p["FS_THR_VALUE"], p["RC_FS_TIMEOUT"], p["FS_OPTIONS"]) == (action, 950, 1.5, 0b1001)


@pytest.mark.parametrize("bad", [{"port": "XX"}, {"port": "GPS1"}, {"protocol": "sbus2"}])
def test_receiver_without_a_usable_port_blocks(bad):
    assert has(gen(rc_receiver={"protocol": "crsf", "port": "TELEM2", **bad})["errors"], "RC Receiver")


# ---------------------------------------------------------------- telemetry and companion
@pytest.mark.parametrize("proto", [1, 2, 10, 43])
@pytest.mark.parametrize("baud", [57, 115, 921])
def test_telemetry(proto, baud):
    p = ok(telemetry=[{"port": "TELEM1", "protocol": proto, "baud": baud}])
    assert p["SERIAL1_PROTOCOL"] == proto and p["SERIAL1_BAUD"] == baud


@pytest.mark.parametrize("label,n", [("TELEM1", 1), ("GPS2", 4), ("TELEM3", 5)])
@pytest.mark.parametrize("flow", [0, 1, 2])
@pytest.mark.parametrize("v", VERSIONS)
def test_flow_control(label, n, flow, v):
    r = gen(v=v, telemetry=[{"port": label, "rtscts": flow}])
    assert values(r)[f"BRD_SER{n}_RTSCTS"] == flow and all(p["known"] for p in r["params"])


@pytest.mark.parametrize("v,n,exists", [("4.5", 5, True), ("4.5", 6, False), ("4.5", 7, False), ("4.5", 8, False), ("4.6", 8, True), ("4.7", 8, True), ("4.7", 9, False)])
def test_flow_control_only_where_the_firmware_has_it(v, n, exists):
    r = gen(v=v, flight_controller=dict(FC, ports=FC["ports"].replace("TELEM3", "UART5")), telemetry=[{"port": f"UART{n}", "rtscts": 1}])
    assert (f"BRD_SER{n}_RTSCTS" in values(r)) is exists and all(p["known"] for p in r["params"])
    assert has(r["warnings"], "flow control", f"SERIAL{n}") is not exists


def test_port_9_has_no_flow_control_parameter():
    p = ok(telemetry=[{"port": "UART9", "rtscts": 1}])
    assert p["SERIAL9_PROTOCOL"] == 2 and "BRD_SER9_RTSCTS" not in p


def test_flow_control_is_left_alone_when_not_chosen():
    assert not any("RTSCTS" in k for k in ok(telemetry=[{"port": "TELEM1"}]))


def test_port_options_go_to_the_port_of_the_same_radio():
    p = ok(telemetry=[{"port": "TELEM1", "ser_options": [2]}, {"port": "TELEM3", "ser_options": [0, 9]}])
    assert p["SERIAL1_OPTIONS"] == 4 and p["SERIAL5_OPTIONS"] == 513


@pytest.mark.parametrize("proto,dds", [(2, None), (45, 1)])
def test_companion(proto, dds):
    p = ok(companion={"port": "TELEM3", "protocol": proto, "baud": 921, "dds_enable": dds})
    assert p["SERIAL5_PROTOCOL"] == proto and p["SERIAL5_BAUD"] == 921 and p.get("DDS_ENABLE") == dds


def test_two_mavlink_devices_with_the_same_baud_share_a_port():
    assert ok(telemetry=[{"port": "TELEM1", "baud": 921}], companion={"port": "TELEM1", "baud": 921})["SERIAL1_BAUD"] == 921


def test_companion_and_telemetry_with_another_baud_on_one_port_conflict():
    r = gen(telemetry=[{"port": "TELEM1", "baud": 57}], companion={"port": "TELEM1", "baud": 921})
    assert has(r["errors"], "SERIAL1") or has(r["errors"], "TELEM1") or has(r["warnings"], "baud")


# ---------------------------------------------------------------- distance sensor
def rng(**kw):
    return {"rng_type": 20, "port": "GPS2", "min_m": .1, "max_m": 12, **kw}


@pytest.mark.parametrize("v,names,unit", [("4.5", ("RNGFND1_MIN_CM", "RNGFND1_MAX_CM", "RNGFND1_GNDCLEAR"), 100),
                                          ("4.6", ("RNGFND1_MIN_CM", "RNGFND1_MAX_CM", "RNGFND1_GNDCLEAR"), 100),
                                          ("4.7", ("RNGFND1_MIN", "RNGFND1_MAX", "RNGFND1_GNDCLR"), 1)])
def test_distances_have_the_unit_of_the_firmware(v, names, unit):
    """cm before 4.7, m since: a wrong unit makes the vehicle trust a sensor 100 times too far (or not at all)."""
    p = ok(v=v, rangefinder=[rng(min_m=.2, max_m=40, gnd_clear_m=.15)])
    assert [p[n] for n in names] == pytest.approx([.2 * unit, 40 * unit, .15 * unit])
    assert not {x for x in p if x.startswith("RNGFND1_M")} - set(names)
    for n in names:
        assert versions.metadata(v)[n]["u"] == {100: "cm", 1: "m"}[unit]


@pytest.mark.parametrize("typ", [20, 19, 27, 8, 11, 37, 35])
def test_serial_sensors(typ):
    p = ok(rangefinder=[rng(rng_type=typ)])
    assert p["SERIAL4_PROTOCOL"] == 9 and p["SERIAL4_BAUD"] == 115 and p["RNGFND1_TYPE"] == typ and p["RNGFND1_ORIENT"] == 25


def test_msp_sensor():
    assert ok(rangefinder=[rng(rng_type=32)])["SERIAL4_PROTOCOL"] == 32


@pytest.mark.parametrize("typ", [25, 7, 16, 15, 21, 14])
def test_i2c_sensors_use_no_port(typ):
    p = ok(rangefinder=[rng(rng_type=typ, addr=41)])
    assert "SERIAL4_PROTOCOL" not in p and p["RNGFND1_ADDR"] == 41


@pytest.mark.parametrize("typ,proto", [(24, 1), (33, 7), (34, 11)])
def test_can_sensors(typ, proto):
    p = ok(rangefinder=[rng(rng_type=typ, can_port=2)])
    assert p["CAN_P2_DRIVER"] == 1 and p["CAN_D1_PROTOCOL"] == proto and "SERIAL4_PROTOCOL" not in p


def test_can_radar_next_to_dronecan_needs_the_other_bus():
    assert has(gen(gps=[CAN_GPS], rangefinder=[rng(rng_type=33, can_port=1)])["errors"], "CAN1", "already used")
    p = ok(gps=[CAN_GPS], rangefinder=[rng(rng_type=33, can_port=2)])
    assert (p["CAN_P1_DRIVER"], p["CAN_D1_PROTOCOL"], p["CAN_P2_DRIVER"], p["CAN_D2_PROTOCOL"]) == (1, 1, 2, 7)


@pytest.mark.parametrize("lo,hi,fine", [(.1, 12, True), (12, 12, False), (13, 12, False), (0, .1, True)])
def test_range_order(lo, hi, fine):
    assert has(gen(rangefinder=[rng(min_m=lo, max_m=hi)])["errors"], "min distance") is not fine


@pytest.mark.parametrize("missing", ["min_m", "max_m"])
def test_the_measuring_range_is_required(missing):
    assert has(gen(rangefinder=[rng(**{missing: None})])["errors"], "is required")


@pytest.mark.parametrize("bad", [{"min_m": "nan"}, {"max_m": "nan"}, {"max_m": "inf"}])
def test_range_that_is_no_number(bad):
    assert gen(rangefinder=[rng(**bad)])["errors"]


def test_two_sensors_down_and_forward():
    p = ok(rangefinder=[rng(), rng(rng_type=8, port="TELEM3", orient=0, max_m=100)])
    assert (p["RNGFND1_ORIENT"], p["RNGFND2_ORIENT"], p["RNGFND2_TYPE"], p["RNGFND2_MAX"], p["SERIAL5_PROTOCOL"]) == (25, 0, 8, 100, 9)


# ---------------------------------------------------------------- optical flow
INDOOR = {"EK3_SRC1_POSXY": 0, "EK3_SRC1_VELXY": 5, "EK3_SRC1_POSZ": 1, "EK3_SRC1_VELZ": 0, "EK3_SRC1_YAW": 1}


@pytest.mark.parametrize("typ,proto", [(4, 18), (8, 18), (5, 2), (7, 32)])
def test_flow_sensor_protocol(typ, proto):
    p = ok(optical_flow={"flow_type": typ, "port": "TELEM3"})
    assert p["SERIAL5_PROTOCOL"] == proto and p["FLOW_TYPE"] == typ


def test_flow_sensor_without_a_serial_port():
    assert 18 not in ports_only(ok(optical_flow={"flow_type": 1})).values()
    assert ok(optical_flow={"flow_type": 6, "can_port": 2})["CAN_P2_DRIVER"] == 1


@pytest.mark.parametrize("gps,nav,indoor", [(None, "gps", True), (None, "flow", True), ([GPS], "flow", True), ([GPS], "gps", False)])
def test_ekf_sources_of_indoor_flight(gps, nav, indoor):
    """With a GPS the EKF must keep using it, otherwise a position flight outdoors runs on the flow sensor alone."""
    p = ok({"nav_source": nav}, gps=gps, optical_flow={"flow_type": 4, "port": "TELEM3"})
    assert {k: p.get(k) for k in INDOOR} == (INDOOR if indoor else dict.fromkeys(INDOOR))


def test_no_flow_sensor_changes_nothing():
    assert not any(k.startswith(("FLOW", "EK3_SRC")) for k in ok(gps=None))


def test_msp_flow_and_msp_distance_share_the_port():
    p = ok(optical_flow={"flow_type": 7, "port": "TELEM3"}, rangefinder=[rng(rng_type=32, port="TELEM3")])
    assert p["SERIAL5_PROTOCOL"] == 32


# ---------------------------------------------------------------- all devices together
def test_no_port_is_ever_given_to_two_devices():
    """Every pair of serial devices on the same port must be refused, whatever the order in which the rules run."""
    dev = {"gps": [GPS], "rc_receiver": {"protocol": "crsf", "port": "GPS1"}, "telemetry": [{"port": "GPS1"}],
           "rangefinder": [rng(port="GPS1")], "optical_flow": {"flow_type": 4, "port": "GPS1"}, "companion": {"port": "GPS1", "protocol": 45},
           "esc": dict(BASE["esc"], serial_telem=True, telem_port="GPS1")}
    for a, b in itertools.combinations(dev, 2):
        r = gen(**{"gps": None, "rc_receiver": None, a: dev[a], b: dev[b]})
        assert has(r["errors"], "GPS1", "already used"), (a, b)


@pytest.mark.parametrize("ports,word", [("TELEM1", "TELEM1"), ("TELEM1=x", ""), ("TELEM1=10", "1-9"), ("TELEM1=-1", "1-9")])
def test_bad_port_table_is_a_message(ports, word):
    r = gen(flight_controller=dict(FC, ports=ports))
    assert has(r["errors"], "Flight controller", word) and not r["params"]
