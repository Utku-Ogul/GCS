"""Program entry of the packaged web GCS (also: python -m app.launcher).

Starts the server on this computer and opens the default browser. One process, no helper programs, no background service: it ends
with Ctrl+C or when its window is closed. --self-test checks a package without a vehicle, a browser or the internet.
"""
from __future__ import annotations

import argparse
import json
import locale
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from . import platform_files
from .i18n import LANG, _

DEFAULT_PORT = 8080


def _port(text: str) -> int:
    n = int(text)
    if not 0 <= n <= 65535:
        raise argparse.ArgumentTypeError("0-65535")
    return n


def _prepare_console() -> None:
    """A Windows console or a redirected output may use an old code page: replace letters it does not know, never fail."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        lang = os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.setlocale(locale.LC_CTYPE, "") or ""
    except locale.Error:
        lang = ""
    LANG.set("tr" if lang.lower().startswith(("tr_", "tr-", "turkish")) else "en")


def listen(host: str, port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        platform_files.listen_option(s)
        s.bind((host, port))
        s.listen(100)
    except OSError:
        s.close()
        raise
    return s


def make_server():
    """uvicorn without the parts this program does not use (WebSockets, reloading, access log)."""
    import uvicorn

    from .main import app
    return uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="none"))


def _open_browser(server, url: str) -> None:
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.05)
    import webbrowser
    webbrowser.open(url)


def serve(host: str, port: int, browser: bool) -> int:
    from .version import version_info
    try:
        sock = listen(host, port)
    except OSError as e:
        print(_("Port {port} could not be opened: {e}", port=port, e=e.strerror or e))
        print(_("The program may already be running. Another port can be chosen with --port 8081"))
        return 1
    port = sock.getsockname()[1]
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else f"[{host}]" if ":" in host else host      # nosec B104 - compared, not bound
    url = f"http://{shown}:{port}"
    env = platform_files.child_env()          # for the browser; our own libraries are found by their absolute path
    os.environ.clear()
    os.environ.update(env)
    server = make_server()
    print(f"GCS {version_info()['build']}: {url}")
    print(_("Your files are in {folder}", folder=platform_files.DATA_DIR))
    print(_("Close this window or press Ctrl+C to stop"), flush=True)
    if browser:
        threading.Thread(target=_open_browser, args=(server, url), daemon=True).start()
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    return 0


# ================================================================= self test
def self_test() -> int:
    """Runs the real server on a free port with an empty data folder; every line printed is one check. Exit status 1 on a failure."""
    if "app.settings" in sys.modules or "app.vehicle" in sys.modules:
        # they have read their file locations already: the checks would write to the real settings and signing keys
        raise RuntimeError("the self test needs a process of its own")
    with tempfile.TemporaryDirectory(prefix="gcs-self-test-", ignore_cleanup_errors=True) as tmp:
        os.environ.update(GCS_DATA_DIR=tmp, GCS_SETTINGS_FILE=os.path.join(tmp, "cfg", "settings.json"),
                          GCS_SIGNING_FILE=os.path.join(tmp, "cfg", "signing_keys.json"))
        os.environ.pop("GCS_LOG_DIR", None)
        platform_files.DATA_DIR = platform_files.data_dir()
        platform_files.LOG_DIR = platform_files.DATA_DIR / "logs"
        failed = 0
        server = thread = None
        try:
            sock = listen("127.0.0.1", 0)
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            server = make_server()
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            end = time.monotonic() + 30
            while not server.started and time.monotonic() < end:
                time.sleep(0.02)
            for name, check in _checks(base):
                try:
                    detail = check()
                    print(f"ok    {name}" + (f": {detail}" if detail else ""))
                except Exception as e:      # noqa: BLE001 - report every failure, go on with the next check
                    failed += 1
                    print(f"FAIL  {name}: {type(e).__name__}: {e}")
        finally:
            if server and thread:
                server.should_exit = True
                thread.join(timeout=10)
    print("self test:", "FAILED" if failed else "passed", flush=True)
    return 1 if failed else 0


def _expect(ok, what="") -> None:
    if not ok:
        raise AssertionError(what)


def _checks(base: str):
    def http(path: str, method="GET", body=None, status=200):
        req = urllib.request.Request(base + path, method=method, headers={"X-GCS-Request": "1", "Content-Type": "application/json"},
                                     data=None if body is None else json.dumps(body).encode())
        try:
            r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15)      # nosec B310 - own server
        except urllib.error.HTTPError as e:
            r = e
        with r:
            data = r.read()
            _expect(r.status == status, f"{method} {path}: HTTP {r.status} {data[:200]!r}")
            return data, r.headers

    def api(*a, **kw):
        return json.loads(http(*a, **kw)[0])

    def version():
        from .version import VERSION, version_info
        _expect(api("/api/version")["version"] == VERSION)
        return version_info()["build"]

    def pages():
        for path, kind in (("/", "text/html"), ("/fly.html", "text/html"), ("/fly.js", "text/javascript"), ("/style.css", "text/css")):
            data, headers = http(path)
            _expect(data and headers["Content-Type"].startswith(kind), f"{path}: {headers['Content-Type']}")

    def parameters():
        parts = {"frame": {"frame_class": 1, "frame_type": 1}, "flight_controller": {"ports": "TELEM1=1, GPS1=3"},
                 "esc": {"protocol": "dshot600"}, "power_module": [{"monitor": 4, "volt_mult": 18.0, "amp_per_volt": 36.0}], "motor": {"kv": 880, "poles": 14}, "propeller": {"diameter_in": 10},
                 "battery": [{"chemistry": "lipo", "cells": 4, "capacity_mah": 5000}]}
        r = api("/api/generate", "POST", {"components": parts, "options": {"initial_tune": True}})
        _expect(r["params"], str(r["errors"]))
        return f"{len(r['params'])} parameters"

    def builds():
        api("/api/builds/self-test", "PUT", {"name": "self-test"})
        _expect(api("/api/builds") == ["self-test"])
        files = list((platform_files.DATA_DIR / "builds").glob("*.json"))
        _expect(len(files) == 1 and platform_files.is_private(files[0]), "not private")
        api("/api/builds/self-test", "DELETE")

    def keys():
        from .vehicle import SIGNING_FILE, load_signing_keys, save_signing_keys
        _expect(str(SIGNING_FILE) == os.environ["GCS_SIGNING_FILE"], "not the test file")
        save_signing_keys({"9": "11" * 32})
        _expect(load_signing_keys() == {"9": "11" * 32} and platform_files.is_private(SIGNING_FILE))

    def turkish():
        from .i18n import _ as translate, catalog_text
        LANG.set("tr")
        _expect(translate("Vehicle not connected") != "Vehicle not connected" and catalog_text("Motor"))

    def mavlink():
        """A vehicle on a UDP port: heartbeat, recording, disconnect."""
        from .vehicle import VEHICLE, mavutil
        m = mavutil.mavlink

        class Out:
            def write(self, b):
                out.sendto(b, ("127.0.0.1", port))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            out.bind(("127.0.0.1", 0))
            stop = threading.Event()
            craft = m.MAVLink(Out(), srcSystem=1, srcComponent=1)

            def beat():
                while not stop.wait(0.1):
                    craft.heartbeat_send(m.MAV_TYPE_QUADROTOR, m.MAV_AUTOPILOT_ARDUPILOTMEGA, 0, 0, 3)
            threading.Thread(target=beat, daemon=True).start()
            try:
                VEHICLE.connect(f"udpin:127.0.0.1:{port}", 57600)
                _expect(VEHICLE.connected)
                time.sleep(0.3)
            finally:
                VEHICLE.disconnect()
                stop.set()
        files = api("/api/replay/files")
        _expect(len(files) == 1 and files[0]["size"] > 50, str(files))
        _expect(platform_files.is_private(platform_files.LOG_DIR / "telemetry" / files[0]["name"]), "not private")

    def ports():
        return f"{len(api('/api/vehicle/ports'))} serial ports"

    return [("version", version), ("pages", pages), ("part catalog and parameters", parameters), ("saved builds", builds),
            ("signing key file", keys), ("translations", turkish), ("MAVLink over UDP and recording", mavlink), ("serial ports", ports)]


# =================================================================
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gcs", description="ArduPilot ground control station in the web browser")
    ap.add_argument("--port", type=_port, default=DEFAULT_PORT, help="port of the web page (default %(default)s, 0 = a free one)")
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on; other computers also need GCS_TOKEN (the browser asks for it as the password) and GCS_ALLOWED_HOSTS")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--version", action="store_true", help="print the version and exit")
    ap.add_argument("--self-test", action="store_true", help="check this installation and exit")
    a = ap.parse_args(argv)
    _prepare_console()
    if a.version:
        from .version import version_info
        print(version_info()["build"])
        return 0
    if a.self_test:
        return self_test()
    status = serve(a.host, a.port, not a.no_browser)
    if status and platform_files.WINDOWS and getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
        input(_("Press Enter to close this window"))      # started with a double click: the window would vanish with the message
    return status


if __name__ == "__main__":
    sys.exit(main())
