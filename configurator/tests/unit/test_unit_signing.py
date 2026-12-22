"""make_key: the key the user chooses. A wrong key means that the vehicle can be reached over USB only."""
import hashlib

import pytest

from app import signing
from app.vehicle import VehicleError

HEX = "0123456789abcdef" * 4


def test_random_keys():
    keys = {signing.make_key("random") for _i in range(50)}
    assert len(keys) == 50 and all(type(k) is bytes and len(k) == 32 and any(k) for k in keys)
    assert signing.make_key("random", "ignored secret") not in keys


@pytest.mark.parametrize("secret,digest", [
    # sha256 test vector (FIPS 180-2), 56 characters
    ("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"),
])
def test_passphrase_is_plain_sha256(secret, digest):
    """The same rule as Mission Planner: the same passphrase must give the same key there."""
    assert signing.make_key("passphrase", secret).hex() == digest


@pytest.mark.parametrize("secret", ["abcdefghijkl", " abcdefghijkl", "abcdefghijkl ", "a b c d e f g", "\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e\u00dc", "x" * 1000, "0" * 64, "пароль-дрона"])
def test_passphrase_is_used_exactly_as_typed(secret):
    assert signing.make_key("passphrase", secret) == hashlib.sha256(secret.encode("utf-8")).digest()


def test_similar_passphrases_give_different_keys():
    base = "correct horse battery"
    variants = [base, base + " ", " " + base, base.upper(), base + "\n", base[:-1]]
    assert len({signing.make_key("passphrase", s) for s in variants}) == len(variants)


@pytest.mark.parametrize("secret", ["", "a", "abcdefghijk", " " * 40, "\t\n" * 20, "  abcdefghijk  ", "\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e"])
def test_short_passphrase_refused(secret):
    """12 characters without surrounding spaces, counted in characters and not in bytes."""
    with pytest.raises(VehicleError, match="at least 12"):
        signing.make_key("passphrase", secret)


@pytest.mark.parametrize("secret", [HEX, HEX.upper(), "0" * 63 + "1", "8" + "0" * 63, "f" * 64])
def test_hex_key(secret):
    key = signing.make_key("hex", secret)
    assert len(key) == 32 and key == int(secret, 16).to_bytes(32, "big")


@pytest.mark.parametrize("secret", ["", HEX[:-1], HEX[:-2], HEX + "0", HEX + "00", HEX + "\n", " " + HEX, HEX + " ", "0x" + HEX[2:], "g" + HEX[1:],
                                    HEX[:32] + ":" + HEX[33:], "٣" * 64, "ａ" * 64, HEX[:-1] + "-"])
def test_malformed_hex_key_refused(secret):
    with pytest.raises(VehicleError, match="64 hexadecimal"):
        signing.make_key("hex", secret)


def test_all_zero_key_refused():
    """In SETUP_SIGNING an all-zero key turns signing off: the user would believe that the link is protected."""
    with pytest.raises(VehicleError, match="signing off"):
        signing.make_key("hex", "0" * 64)


@pytest.mark.parametrize("source", ["", "HEX", "Random", "file", None])
def test_unknown_source_never_gives_a_key_silently(source):
    with pytest.raises(VehicleError):
        signing.make_key(source, "not a hex key at all")


@pytest.mark.parametrize("source,secret", [("passphrase", "s3cret"), ("hex", "abc123secret")])
def test_error_does_not_repeat_the_secret(source, secret):
    with pytest.raises(VehicleError) as e:
        signing.make_key(source, secret)
    assert secret not in str(e.value)
