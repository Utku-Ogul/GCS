"""MAVLink2 signing keys chosen by the user: random, from a passphrase or as 64 hex digits."""
from __future__ import annotations

import hashlib
import re
import secrets

from .i18n import _
from .vehicle import VehicleError, set_label  # noqa: F401 — set_label belongs to the same screen

MIN_PASSPHRASE = 12


def make_key(source: str, secret: str = "") -> bytes:
    if source == "random":
        return secrets.token_bytes(32)
    if source == "passphrase":
        if len(secret.strip()) < MIN_PASSPHRASE:
            raise VehicleError(_("The passphrase must have at least {n} characters", n=MIN_PASSPHRASE))
        return hashlib.sha256(secret.encode("utf-8")).digest()      # the same rule as Mission Planner
    if not re.fullmatch(r"[0-9a-fA-F]{64}", secret):
        raise VehicleError(_("The key must be exactly 64 hexadecimal digits (32 bytes)"))
    key = bytes.fromhex(secret)
    if not any(key):
        raise VehicleError(_("An all-zero key means \"signing off\" and cannot be used"))
    return key
