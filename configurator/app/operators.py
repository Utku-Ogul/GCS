"""Who is in control: one browser at a time, held as a lease that its open screen keeps renewing.

A browser is recognised by a random id it keeps to itself (X-GCS-Client); others only ever see a short public id and the name.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from urllib.parse import unquote

from .i18n import _
from .safety import SafetyError
from .settings import SETTINGS

LEASE_S = 10.0
CLIENT_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def client_id(value: str | None) -> str | None:
    return value if value and CLIENT_RE.match(value) else None


def clean_name(value: str | None, fallback: str) -> str:
    text = "".join(c for c in unquote(value or "") if c.isprintable()).strip()
    return text[:40] or fallback


def public_id(cid: str) -> str:
    return hashlib.sha256(cid.encode()).hexdigest()[:10]


class Operators:
    def __init__(self) -> None:
        self.clock = time.monotonic
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.holder: str | None = None
            self._renewed = 0.0
            self._ever = False                         # nobody has held control since the server started
            self._yielded: set[str] = set()            # gave control up: must ask for it again
            self._seen: dict[str, tuple[str, float]] = {}      # id -> (name, last seen)

    # ------------------------------------------------------------------ rules (call with the lock held)
    def _live(self) -> bool:
        return self.holder is not None and self.clock() - self._renewed < LEASE_S

    def _grant(self, cid: str) -> None:
        self.holder, self._renewed, self._ever = cid, self.clock(), True
        self._yielded.discard(cid)

    # ------------------------------------------------------------------ use
    def permit(self, cid: str | None, armed: bool, acquire: bool = True) -> bool:
        """May this client work with the vehicle now? Renews its lease, or gives it a free one (acquire=True)."""
        if not SETTINGS.get("operator_lock"):
            return True
        with self._lock:
            if cid is not None and cid == self.holder:
                self._renewed = self.clock()           # also after a pause, as long as nobody else took over
                return True
            if self._live():
                return False
            if armed and self._ever:                   # in flight control never changes hands silently
                return cid is None and self.holder is None
            if cid is None:
                return True                            # scripts without an id, only while nobody is in control
            if cid in self._yielded:
                return False
            if acquire:
                self._grant(cid)
            return True

    def take(self, cid: str | None, armed: bool, confirm: bool = False) -> None:
        if cid is None:
            raise SafetyError(_("This browser did not identify itself — reload the page"), 422)
        with self._lock:
            if self.holder == cid:
                self._renewed = self.clock()
                return
            if self._live():
                raise SafetyError(_("Someone else is in control. They must hand over or release control first"), 423)
            if self.holder is not None and armed and not confirm:
                raise SafetyError(_("The vehicle is ARMED and its operator no longer answers. Take over control?"), need_confirm=True)
            self._grant(cid)

    def _require(self, cid: str | None) -> None:
        if cid is None or cid != self.holder:
            raise SafetyError(_("Only the operator in control can do this"), 423)

    def release(self, cid: str | None, armed: bool = False, confirm: bool = False) -> None:
        with self._lock:
            self._require(cid)
            if armed and not confirm:                   # the heartbeat of this station ends together with the control
                raise SafetyError(_("The vehicle is ARMED. If nobody takes over at once, nobody can command it, no warnings are shown and its GCS "
                                    "failsafe may act (RTL or landing). Release control?"), need_confirm=True)
            self._yielded.add(cid)
            self.holder = None

    def give(self, cid: str | None, to: str) -> None:
        with self._lock:
            self._require(cid)
            target = next((c for c in self._waiting() if public_id(c) == to), None)
            if target is None:
                raise SafetyError(_("This person is no longer waiting"), 404)
            self._yielded.add(cid)
            self._grant(target)

    def _waiting(self) -> list[str]:
        now = self.clock()
        self._seen = {c: v for c, v in self._seen.items() if now - v[1] < LEASE_S}
        return [c for c in self._seen if c != self.holder]

    def status(self, cid: str | None, armed: bool, name: str | None = None) -> dict:
        with self._lock:
            if not SETTINGS.get("operator_lock"):
                return {"lock": False, "you": "operator", "holder": None, "free": True, "need_confirm": False, "waiting": []}
            if cid and (cid in self._seen or len(self._seen) < 50):
                self._seen[cid] = (clean_name(name, _("Browser {id}", id=public_id(cid)[:4])), self.clock())
            mine = cid is not None and cid == self.holder
            live = self._live()
            return {
                "lock": True, "you": "operator" if mine else "waiting", "free": not live,
                "holder": self._seen.get(self.holder, (None,))[0] if self.holder else None,
                "need_confirm": bool(not live and self.holder and armed),
                "waiting": [{"id": public_id(c), "name": self._seen[c][0]} for c in self._waiting()] if mine else [],
            }


OPERATORS = Operators()
