"""MAVLink2 signing (REPORT.md: udp_injection / link_replay / signing_regression / RT-06).

The real pymavlink parser is used in memory: the "vehicle" produces signed packets, the "attacker" unsigned ones or ones with
a wrong key; our link must accept only the correctly signed ones.
"""
import stat
import threading
import time

import pytest
from fastapi.testclient import TestClient
from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

from app.link import SOURCE_COMPONENT
from app import platform_files, vehicle as vmod
from app.main import app
from app.vehicle import VEHICLE, packet_signed, signing_timestamp
from fakes import FakeMav, fake_vehicle
from platform_checks import assert_private

KEY = bytes(range(32))
H = {"X-GCS-Request": "1"}


class _Out:
    def __init__(self):
        self.buf = bytearray()

    def write(self, b):
        self.buf += b


def encoder(key=None, sysid=1, ts_offset=0):
    """The side producing packets (vehicle or attacker)."""
    out = _Out()
    m = mavlink2.MAVLink(out, srcSystem=sysid, srcComponent=1)
    if key:
        m.signing.secret_key = key
        m.signing.sign_outgoing = True
        m.signing.link_id = 0
        m.signing.timestamp = signing_timestamp() + ts_offset
    return m, out


class SigConn:
    """Fake link with the real MAVLink parser (uses mavfile.setup_signing)."""
    def __init__(self):
        self.mav = mavlink2.MAVLink(_Out(), srcSystem=vmod.SOURCE_SYSTEM, srcComponent=SOURCE_COMPONENT)
        self.mav.robust_parsing = True
        self.sent = []

    setup_signing = mavutil.mavfile.setup_signing
    disable_signing = mavutil.mavfile.disable_signing

    def feed(self, data: bytes):
        """Parse the incoming bytes; return the accepted messages."""
        out = []
        for b in data:
            try:
                m = self.mav.parse_char(bytes([b]))
            except Exception:
                m = None
            if m is not None and m.get_type() != "BAD_DATA":
                out.append(m)
        return out

    def close(self):
        pass


@pytest.fixture
def keyfile(tmp_path, monkeypatch):
    f = tmp_path / "cfg" / "signing_keys.json"
    monkeypatch.setattr(vmod, "SIGNING_FILE", f)
    return f


def _hb(m):
    m.heartbeat_send(mavlink2.MAV_TYPE_QUADROTOR, mavlink2.MAV_AUTOPILOT_ARDUPILOTMEGA, 0, 0, 3)


def _pv(m, name=b"FS_GCS_ENABLE", value=0.0):
    m.param_value_send(name, value, mavlink2.MAV_PARAM_TYPE_INT8, 900, 1)


# ------------------------------------------------------------------ parser level
def test_signed_packet_detected_without_key():
    veh, out = encoder(KEY)
    _hb(veh)
    msgs = SigConn().feed(bytes(out.buf))
    assert msgs and packet_signed(msgs[0])
    plain, out2 = encoder()
    _hb(plain)
    assert not packet_signed(SigConn().feed(bytes(out2.buf))[0])


def test_with_key_only_correctly_signed_packets_accepted():
    """RT-06: with a key active, an unsigned/wrong-key PARAM_VALUE from the same sysid is not accepted."""
    c = SigConn()
    c.setup_signing(KEY, sign_outgoing=True, allow_unsigned_callback=VEHICLE._allow_unsigned,
                    initial_timestamp=signing_timestamp())
    good, gout = encoder(KEY)
    _pv(good, value=1.0)
    spoof, sout = encoder(None)                     # unsigned fake vehicle (sysid 1)
    _pv(spoof, value=0.0)
    wrong, wout = encoder(bytes(32 * [7]))          # wrong key
    _pv(wrong, value=0.0)
    assert len(c.feed(bytes(gout.buf))) == 1
    assert c.feed(bytes(sout.buf)) == []
    assert c.feed(bytes(wout.buf)) == []
    assert c.mav.signing.reject_count >= 1 and c.mav.signing.badsig_count >= 1


def test_replay_of_old_signed_packet_rejected():
    """link_replay: replaying the same signed packet is rejected (the timestamp cannot go back)."""
    c = SigConn()
    c.setup_signing(KEY, sign_outgoing=True, allow_unsigned_callback=VEHICLE._allow_unsigned,
                    initial_timestamp=signing_timestamp())
    veh, out = encoder(KEY)
    _pv(veh)
    pkt = bytes(out.buf)
    assert len(c.feed(pkt)) == 1
    assert c.feed(pkt) == [], "a replayed signed packet was accepted"


def test_radio_status_allowed_unsigned():
    """A SiK radio cannot sign its own RADIO_STATUS packet: only that one is accepted unsigned."""
    c = SigConn()
    c.setup_signing(KEY, allow_unsigned_callback=VEHICLE._allow_unsigned, initial_timestamp=signing_timestamp())
    radio, out = encoder(None, sysid=51)
    radio.radio_status_send(200, 190, 100, 0, 0, 0, 0)
    assert len(c.feed(bytes(out.buf))) == 1


def test_our_outgoing_packets_are_signed():
    c = SigConn()
    c.setup_signing(KEY, sign_outgoing=True, initial_timestamp=signing_timestamp())
    c.mav.file = _Out()
    c.mav.heartbeat_send(mavlink2.MAV_TYPE_GCS, mavlink2.MAV_AUTOPILOT_INVALID, 0, 0, 0)
    buf = bytes(c.mav.file.buf)
    assert buf[0] == 0xFD and buf[2] & 0x01 and len(buf) == 10 + 9 + 2 + 13      # header + payload + CRC + 13 byte signature


# ------------------------------------------------------------------ key file
def test_key_file_private(keyfile):
    vmod.save_signing_keys({"1": KEY.hex()})
    assert_private(keyfile)
    assert_private(keyfile.parent)
    assert vmod.load_signing_keys() == {"1": KEY.hex()}



def test_default_key_location_outside_project():
    """The key is not written to the project folder (code that is shared/backed up)."""
    root = vmod.Path(__file__).resolve().parents[2]
    for windows in (False, True):
        assert root not in platform_files.config_dir(windows, {}).parents
    assert platform_files.config_dir(False) == vmod.Path.home() / ".config" / "gcs-configurator"
    assert 'platform_files.CONFIG_DIR / "signing_keys.json"' in (root / "app" / "vehicle.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------ enable / disable flow
def _with_sigconn():
    c = SigConn()
    saved = VEHICLE.conn
    VEHICLE.conn = c
    return c, saved


def test_enable_signing_sends_key_and_verifies(keyfile):
    with fake_vehicle(armed=False):
        c, saved = _with_sigconn()
        try:
            sent = {}
            c.mav.setup_signing_send = lambda ts, tc, key, t0: sent.update(key=bytes(key), ts=t0)

            def vehicle_starts_signing():                     # the vehicle takes the key and sends a signed heartbeat
                time.sleep(0.2)
                veh, out = encoder(sent["key"])
                _hb(veh)
                for m in c.feed(bytes(out.buf)):
                    VEHICLE._handle(m)
            threading.Thread(target=vehicle_starts_signing, daemon=True).start()
            VEHICLE.enable_signing(timeout=3)
            assert len(sent["key"]) == 32 and sent["key"] != bytes(32)
            assert vmod.load_signing_keys()["1"] == sent["key"].hex()
            st = VEHICLE.signing_status()
            assert st["active"] and st["vehicle_signed"] and st["key_stored"]
        finally:
            VEHICLE.conn = saved
            VEHICLE.signing_active = False


def test_enable_signing_rolls_back_if_vehicle_ignores_key(keyfile):
    """If the vehicle does not accept the key (e.g. a radio link) the local key is rolled back: we do not lock ourselves out."""
    with fake_vehicle(armed=False):
        c, saved = _with_sigconn()
        try:
            c.mav.setup_signing_send = lambda *a: None
            with pytest.raises(vmod.VehicleError, match="USB"):
                VEHICLE.enable_signing(timeout=0.3)
            assert "1" not in vmod.load_signing_keys()
            assert not VEHICLE.signing_active and c.mav.signing.secret_key is None
        finally:
            VEHICLE.conn = saved


def test_disable_signing_sends_zero_key(keyfile):
    with fake_vehicle(armed=False):
        c, saved = _with_sigconn()
        try:
            vmod.save_signing_keys({"1": KEY.hex()})
            VEHICLE._apply_signing()
            sent = {}
            c.mav.setup_signing_send = lambda ts, tc, key, t0: sent.update(key=bytes(key))

            def vehicle_stops_signing():
                time.sleep(0.2)
                plain, out = encoder(None)
                _hb(plain)
                for m in c.feed(bytes(out.buf)):
                    VEHICLE._handle(m)
            with VEHICLE._cv:
                VEHICLE.vehicle_signed = True
            threading.Thread(target=vehicle_stops_signing, daemon=True).start()
            VEHICLE.disable_signing(timeout=3)
            assert sent["key"] == bytes(32)
            assert "1" not in vmod.load_signing_keys() and not VEHICLE.signing_active
        finally:
            VEHICLE.conn = saved
            VEHICLE.signing_active = False


# ------------------------------------------------------------------ API
@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8080")


def test_signing_api_needs_confirm_and_disarmed(client, keyfile):
    with fake_vehicle(armed=False):
        r = client.post("/api/vehicle/signing", json={"enable": True}, headers=H)
        assert r.status_code == 409 and r.json()["detail"]["need_confirm"]
    with fake_vehicle(armed=True, alt=10):
        r = client.post("/api/vehicle/signing", json={"enable": True, "confirm": True}, headers=H)
        assert r.status_code == 409 and "ARM" in r.text
    assert not keyfile.exists()


def test_flight_state_reports_signing(client):
    with fake_vehicle():
        st = client.get("/api/flight", headers=H).json()
        assert set(st["signing"]) >= {"active", "vehicle_signed", "key_stored", "rejected", "bad_signatures"}


def test_ui_shows_signing_state():
    web = vmod.Path(__file__).resolve().parents[2] / "web"
    js = (web / "fly.js").read_text(encoding="utf-8")
    assert "renderSigning" in js and "No key" in js and "/api/vehicle/signing" in (web / "security.js").read_text(encoding="utf-8")
