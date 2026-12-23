"""The observer door: a second, read-only web server for people on other computers who only want to watch.

It is a separate application on a separate port. It has no route that changes anything or that makes us send something to the
vehicle, refuses every method except GET, and counts for nothing in the operator presence or the control lease.
"""
from __future__ import annotations

import os
import secrets
import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import platform_files
from .i18n import LANG, _, lang_from_header
from .operators import clean_name
from .safety import CSP, SafeJSON, SafetyError
from .settings import SETTINGS
from .version import version_info

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # without 0/O and 1/I
IDLE_S = 10.0                    # an observer that stops asking frees the place
WRONG_LIMIT, WRONG_WINDOW_S, BLOCK_S = 10, 60.0, 60.0


class ObserverDoor:
    def __init__(self) -> None:
        self.clock = time.monotonic
        self.port = int(os.environ.get("GCS_OBSERVER_PORT", "8090"))
        self.port_open: int | None = None
        self.code: str | None = None
        self._sessions: dict[str, dict] = {}
        self._wrong: dict[str, list[float]] = {}
        self._blocked: dict[str, float] = {}
        self._lock = threading.RLock()
        self._server = self._thread = self._sock = None
        self.views: dict = {}            # path -> function returning the data; filled by main.py
        self.app = self._build_app()

    # ------------------------------------------------------------------ opening and closing
    def open(self, serve: bool = True) -> None:
        self.close()
        port = self.port
        if serve:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            platform_files.listen_option(s)
            try:
                s.bind(("0.0.0.0", port))      # nosec B104 — the purpose of this door; off by default, needs the code
                s.listen(64)                   # visitors can connect from the moment we show the code
            except OSError as e:
                s.close()
                raise SafetyError(_("Port {port} for observers could not be opened: {e}", port=port, e=e)) from None
            port = s.getsockname()[1]
            self._sock = s
            self._server = uvicorn.Server(uvicorn.Config(self.app, log_level="warning", lifespan="off", access_log=False))
            self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [s]}, name="observer-door", daemon=True)
        with self._lock:
            self._wrong.clear(); self._blocked.clear()
            self._new_code()
            self.port_open = port
        if self._thread:
            self._thread.start()

    def close(self) -> None:
        with self._lock:
            self.port_open = self.code = None
            self._sessions.clear()
        if self._server:
            self._server.should_exit = self._server.force_exit = True
            self._thread.join(timeout=2)
            self._sock.close()
        self._server = self._thread = self._sock = None

    def _new_code(self) -> None:
        self.code = "".join(secrets.choice(ALPHABET) for _i in range(8))

    # ------------------------------------------------------------------ people
    def _expire(self) -> None:
        now = self.clock()
        self._sessions = {k: s for k, s in self._sessions.items() if now - s["last"] < IDLE_S}

    def join(self, ip: str, code: str | None, name: str | None) -> tuple[int, dict | str]:
        with self._lock:
            now = self.clock()
            if self._blocked.get(ip, 0) > now:
                return 429, _("Too many wrong codes — wait a minute")
            if self.code is None or not secrets.compare_digest((code or "").encode(), self.code.encode()):
                recent = [t for t in self._wrong.get(ip, []) if now - t < WRONG_WINDOW_S] + [now]
                if len(self._wrong) > 1000:
                    self._wrong.clear()
                self._wrong[ip] = recent
                if len(recent) >= WRONG_LIMIT:
                    self._blocked[ip] = now + BLOCK_S
                    self._wrong.pop(ip)
                return 403, _("Wrong access code")
            self._expire()
            if len(self._sessions) >= SETTINGS.get("max_observers"):
                return 429, _("All observer places are taken")
            token = secrets.token_urlsafe(24)
            self._sessions[token] = {"id": secrets.token_hex(5), "name": clean_name(name, _("Observer")), "ip": ip, "last": now}
            return 200, {"session": token}

    def _known(self, token: str | None) -> bool:
        with self._lock:
            self._expire()
            s = self._sessions.get(token or "")
            if s:
                s["last"] = self.clock()
            return s is not None

    def sessions(self) -> list[dict]:
        with self._lock:
            self._expire()
            return [{"id": s["id"], "name": s["name"], "ip": s["ip"]} for s in self._sessions.values()]

    def remove(self, sid: str) -> bool:
        """The removed person also knows the code, so new visitors need a new one; the others stay connected."""
        with self._lock:
            n = len(self._sessions)
            self._sessions = {k: s for k, s in self._sessions.items() if s["id"] != sid}
            if len(self._sessions) == n:
                return False
            self._new_code()
            return True

    def info(self) -> dict:
        return {"open": self.port_open is not None, "port": self.port_open, "code": self.code, "addresses": _addresses(),
                "max": SETTINGS.get("max_observers"), "sessions": self.sessions()}

    # ------------------------------------------------------------------ the read-only application
    def _build_app(self) -> FastAPI:
        app = FastAPI(default_response_class=SafeJSON, openapi_url=None, docs_url=None, redoc_url=None)

        @app.middleware("http")
        async def gate(request: Request, call_next):
            LANG.set(lang_from_header(request.headers.get("x-gcs-lang")))
            path = request.url.path
            if request.method not in ("GET", "HEAD"):
                resp = JSONResponse({"detail": _("Observers can only watch")}, status_code=403)
            elif path.startswith("/api/") and path not in ("/api/observe/join", "/api/version"):
                if path not in self.views:
                    resp = JSONResponse({"detail": _("Observers can only watch")}, status_code=403)
                elif not self._known(request.headers.get("x-gcs-observer")):
                    resp = JSONResponse({"detail": _("Not admitted: enter the access code")}, status_code=401)
                else:
                    resp = await call_next(request)
            else:
                resp = await call_next(request)
            resp.headers["Content-Security-Policy"] = CSP
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["X-Frame-Options"] = "DENY"
            resp.headers["Referrer-Policy"] = "no-referrer"
            resp.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
            return resp

        @app.get("/api/version")
        def version():
            return version_info()

        @app.get("/api/observe/join")
        def join(request: Request):
            ip = request.client.host if request.client else "?"
            status, body = self.join(ip, request.headers.get("x-gcs-observer-code"), request.headers.get("x-gcs-name"))
            return JSONResponse(body if status == 200 else {"detail": body}, status_code=status)

        @app.get("/api/{path:path}")
        def view(path: str):
            return self.views["/api/" + path]()

        @app.get("/")
        def page():
            html = (WEB_DIR / "fly.html").read_text(encoding="utf-8")
            return HTMLResponse(html.replace('<body class="fly">', '<body class="fly observer" data-observer="1">', 1))

        app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
        return app


def _addresses() -> list[str]:
    """This computer's address on the local network. A UDP connect sends nothing; it only selects the interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        return [] if ip.startswith("127.") else [ip]
    except OSError:
        return []


DOOR = ObserverDoor()
