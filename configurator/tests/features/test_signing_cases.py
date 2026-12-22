"""link_security.yaml, area "signing": keys chosen by the user, over a real UDP link with a simulated autopilot."""
import hashlib
import logging
import threading
import time

import pytest

from app import signing, vehicle as vmod
from app.vehicle import VEHICLE, Vehicle, VehicleError, load_signing_keys, save_signing_keys
from fakes import fake_vehicle
from platform_checks import assert_private
from feature_utils import A, Encoder, Peer, hdr, wait

KEY_A, KEY_B = bytes(range(32)), bytes(range(1, 33))
HEX = "0123456789abcdef" * 4


class Autopilot(Peer):
    """Takes a key from SETUP_SIGNING like ArduPilot over USB (accept=True) or ignores it."""

    def __init__(self, port, sysid=1, key=None, accept=True, delay=0.0):
        super().__init__(port, sysid, key=key)
        self.accept, self.delay, self.setups, self.armed = accept, delay, [], False
        self.pending = None
        self._stop = threading.Event()
        self.lock = threading.Lock()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self._stop.wait(0.05):
            with self.lock:
                for m in self.received():
                    if m.get_type() == "SETUP_SIGNING":
                        key = bytes(m.secret_key)
                        self.setups.append(key)
                        if self.accept:
                            self.pending = (time.monotonic() + self.delay, key)
                if self.pending and time.monotonic() >= self.pending[0]:
                    self.sign(None if self.pending[1] == bytes(32) else self.pending[1])
                    self.pending = None
                try:
                    self.tx(self.hb(self.armed))
                except OSError:
                    return

    def close(self):
        self._stop.set()
        time.sleep(0.06)
        super().close()


@pytest.fixture
def rig(monkeypatch):
    """rig(sysid=, key=, stored=, ...) -> (Vehicle, Autopilot)"""
    from app import link
    monkeypatch.setattr(Vehicle, "_request_version", lambda self: None)
    made = []

    def make(stored=None, **kw):
        probe = link.GuardedUdp("127.0.0.1", 0); port = probe.port_number; probe.close()
        if stored:
            save_signing_keys({**load_signing_keys(), str(kw.get("sysid", 1)): stored.hex()})
        ap = Autopilot(port, **kw)
        v = Vehicle()
        made.append((v, ap))
        v.connect(f"udpin:127.0.0.1:{port}", timeout=5)
        return v, ap
    yield make
    for v, ap in made:
        v.disconnect(); ap.close()


def stored(sysid=1):
    return load_signing_keys().get(str(sysid))


# ------------------------------------------------------------------ choosing the key
def test_random_key_length(rig):
    v, ap = rig()
    v.enable_signing(signing.make_key("random"))
    k = bytes.fromhex(stored())
    assert len(k) == 32 and any(k) and ap.setups == [k]
    assert v.signing_status()["active"] and wait(lambda: v.vehicle_signed)
    assert signing.make_key("random") != signing.make_key("random")


def test_passphrase_eleven_rejected():
    with pytest.raises(VehicleError):
        signing.make_key("passphrase", "  abcdefghijk  ")


def test_passphrase_twelve_unchanged(rig):
    text = "  abcdefghijké  "
    key = signing.make_key("passphrase", text)
    assert key == hashlib.sha256(text.encode("utf-8")).digest()
    v, ap = rig()
    v.enable_signing(key)
    assert stored() == key.hex() and v.signing_status()["active"]


def test_hex_length_boundary():
    assert signing.make_key("hex", HEX) == bytes.fromhex(HEX)
    for bad in (HEX[:63], HEX + "0", HEX[:62] + "zz", HEX[:32] + " " + HEX[33:], ""):
        with pytest.raises(VehicleError):
            signing.make_key("hex", bad)


def test_zero_key_refused(client):
    with pytest.raises(VehicleError):
        signing.make_key("hex", "0" * 64)
    save_signing_keys({"1": KEY_A.hex()})
    with fake_vehicle() as fv:
        r = client.post("/api/vehicle/signing", headers=hdr(A),
                        json={"enable": True, "confirm": True, "source": "hex", "secret": "0" * 64})
        assert r.status_code == 422 and fv.sent == []
    assert stored() == KEY_A.hex()


# ------------------------------------------------------------------ storage and disclosure
def test_keys_are_per_system(rig):
    signing.set_label(1, "Survey")
    v1, _a = rig(sysid=1, key=KEY_A, stored=KEY_A)
    assert wait(lambda: v1.vehicle_signed) and v1.signing_status()["label"] == "Survey"
    v2, _b = rig(sysid=2, key=KEY_B, stored=KEY_B)
    assert wait(lambda: v2.connected and v2.vehicle_signed) and v2.signing_status()["label"] == ""
    assert (stored(1), stored(2)) == (KEY_A.hex(), KEY_B.hex())
    v1b, _c = rig(sysid=1, key=KEY_A)
    assert wait(lambda: v1b.connected and v1b.vehicle_signed) and v1b.signing_status()["bad_signatures"] == 0


def test_key_storage_owner_only():
    save_signing_keys({"1": KEY_A.hex()})
    signing.set_label(1, "Survey")
    assert_private(vmod.SIGNING_FILE)
    assert_private(vmod.SIGNING_FILE.parent)
    assert load_signing_keys() == {"1": KEY_A.hex()}


def test_key_disclosure_only_on_export(client, caplog):
    caplog.set_level(logging.DEBUG)
    save_signing_keys({"1": KEY_A.hex()})
    secret = KEY_A.hex()
    with fake_vehicle():
        VEHICLE.signing_key_stored = True
        routine = ["/api/vehicle/signing", "/api/vehicle", "/api/flight", "/api/settings", "/api/operator"]
        for p in routine:
            assert secret not in client.get(p, headers=hdr(A)).text
        r = client.post("/api/vehicle/signing/export", headers=hdr(A), json={})
        assert r.status_code == 409 and secret not in r.text
        r = client.post("/api/vehicle/signing/export", headers=hdr(A), json={"confirm": True})
        assert r.json()["key"] == secret and r.headers["cache-control"] == "no-store"
        for p in routine:
            assert secret not in client.get(p, headers=hdr(A)).text
        VEHICLE.signing_key_stored = False
    assert secret not in caplog.text


# ------------------------------------------------------------------ changing a key
@pytest.mark.parametrize("body", [{"enable": True}, {"enable": True, "source": "hex", "secret": HEX}, {"enable": False}])
def test_key_changes_need_confirmation(client, body):
    with fake_vehicle() as fv:
        r = client.post("/api/vehicle/signing", headers=hdr(A), json=body)
        assert r.status_code == 409 and r.json()["detail"]["need_confirm"] and fv.sent == []
    assert load_signing_keys() == {}


@pytest.mark.parametrize("key,op", [(None, "set"), (KEY_A, "set"), (KEY_A, "remove")])
def test_armed_key_changes_refused(rig, key, op):
    v, ap = rig(key=key, stored=key)
    ap.armed = True
    assert wait(lambda: v.armed)
    with pytest.raises(VehicleError):
        v.enable_signing(KEY_B) if op == "set" else v.disable_signing()
    time.sleep(0.15)
    assert ap.setups == [] and stored() == (key.hex() if key else None)


def test_key_change_verified_before_deadline(rig):
    v, ap = rig(key=KEY_A, stored=KEY_A, delay=1.0)
    assert wait(lambda: v.vehicle_signed)
    v.enable_signing(KEY_B, timeout=2.0)                     # the answer comes late but inside the window
    assert stored() == KEY_B.hex()
    good = v.conn.mav.signing.goodsig_count
    assert wait(lambda: v.conn.mav.signing.goodsig_count > good + 2)


@pytest.mark.parametrize("key,op", [(None, "set"), (KEY_A, "set"), (KEY_A, "remove")])
def test_key_timeout_restores_previous(rig, key, op):
    v, ap = rig(key=key, stored=key, accept=False)
    if key:
        assert wait(lambda: v.vehicle_signed)
    with pytest.raises(VehicleError):
        v.enable_signing(KEY_B, timeout=0.7) if op == "set" else v.disable_signing(timeout=0.7)
    assert stored() == (key.hex() if key else None) and v.signing_status()["active"] is bool(key)
    t = v.last_heartbeat
    assert wait(lambda: v.last_heartbeat > t)                # traffic of the previous state still arrives


def test_adopts_key_the_vehicle_already_uses(rig):
    """A second computer: the vehicle already signs, the user types the same passphrase; nothing is sent to the vehicle."""
    v, ap = rig(key=KEY_A)
    assert wait(lambda: v.vehicle_signed) and not v.signing_status()["active"]
    v.enable_signing(KEY_A)
    assert ap.setups == [] and stored() == KEY_A.hex() and v.signing_status()["active"]


# ------------------------------------------------------------------ what gets through
def test_active_key_authentication_filter(rig):
    v, ap = rig(key=KEY_A, stored=KEY_A)
    assert wait(lambda: v.vehicle_signed)
    seen = []
    v.hooks.append(lambda m: seen.append((m.get_type(), getattr(m, "roll", None))))
    with ap.lock:
        good = ap.att(0.4)
        ap.sign(None); plain, radio = ap.att(0.1), ap.radio_status(100, 100, 100, 5, 5, 0, 0)
        ap.sign(KEY_B); wrong = ap.att(0.2)
        ap.sign(KEY_A)
        ap.tx(plain, wrong, radio, ap.att(0.4), good)
    assert wait(lambda: any(t == "ATTITUDE" for t, _r in seen))
    time.sleep(0.1)
    assert {round(r, 2) for t, r in seen if t == "ATTITUDE"} == {0.4}
    assert any(t == "RADIO_STATUS" for t, _r in seen)


@pytest.mark.parametrize("offset", [0, 10 ** 12])
def test_forged_packet_does_not_block_the_vehicle(rig, offset):
    """A packet signed with another key and a later timestamp must not make the packets of the vehicle look old."""
    v, ap = rig(key=KEY_A, stored=KEY_A)
    assert wait(lambda: v.vehicle_signed)
    seen = []
    v.hooks.append(lambda m: m.get_type() == "ATTITUDE" and seen.append(round(m.roll, 2)))
    with ap.lock:
        ap.mav.signing.timestamp += 100
        real = ap.att(0.4)
        forger = Encoder(key=KEY_B, ts_offset=offset + 1000)
        ap.tx(forger.att(0.2), real)
    assert wait(lambda: seen == [0.4]), seen
    assert v.signing_status()["bad_signatures"] == 1 and v.signing_status()["vehicle_signed"]


def test_signed_timestamp_replay(rig):
    v, ap = rig(key=KEY_A, stored=KEY_A)
    assert wait(lambda: v.vehicle_signed)
    seen = []
    v.hooks.append(lambda m: m.get_type() == "ATTITUDE" and seen.append(round(m.roll, 2)))
    with ap.lock:
        ap.sign(KEY_A)
        x = ap.att(0.1)
        y = ap.att(0.2)
        ap.tx(x, x, y, x)
    assert wait(lambda: 0.2 in seen)
    time.sleep(0.1)
    assert seen == [0.1, 0.2]


