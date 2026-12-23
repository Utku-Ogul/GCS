"""GCS Parts Configurator — web API + user interface.

Run:  scripts/configurator.sh   (or: uvicorn app.main:app --port 8080)
"""
from __future__ import annotations

import json
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import math

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from . import catalog, paramfile, platform_files, rules, safety, telemetry, versions
from .adsb import TRAFFIC
from .observers import DOOR
from .operators import OPERATORS, clean_name, client_id
from .simulator import SIM, SimError, adapt, find_program, make_plan
from .settings import PROTECTIONS, SETTINGS, valid as settings_valid
from .signing import make_key
from .telemetry import REPLAY, TlogError
from .safety import PRESENCE, SafeJSON, SafetyError
from .vehicle import SOURCE_SYSTEM
from .flight import COPTER_ONLY, FLIGHT, MISSION_COMMANDS, MISSION_FRAMES, NAV_WITHOUT_POS, NoAnswer, PLANE_FIELDS, PLANE_ONLY
from .logs import LOGS, summarize as summarize_log
from .version import VERSION, version_info
from .i18n import LANG, _, lang_from_header, start_thread
from .vehicle import BACKUP_DIR, LINK_LOST_S, VEHICLE, VehicleError, load_signing_keys, mavutil, same_value, set_label

M = mavutil.mavlink
ROOT = Path(__file__).resolve().parent.parent
BUILDS_DIR = platform_files.DATA_DIR / "builds"
WEB_DIR = ROOT / "web"
platform_files.fix_mime_types()

VEHICLE.hooks.append(TRAFFIC.handle)


@asynccontextmanager
async def lifespan(_app):
    platform_files.stop_when_terminal_closes()
    if SETTINGS.get("observers"):          # switched on before the restart: open again, with a new code
        try:
            DOOR.open()
        except SafetyError as e:
            print(f"observer door: {e}")
    yield
    DOOR.close()
    REPLAY.stop()
    SIM.stop()


app = FastAPI(title="GCS Parts Configurator", version=VERSION, lifespan=lifespan, default_response_class=SafeJSON)

# Endpoints that count as a status query: while the browser polls them "an operator is present"
PRESENCE_PATHS = ("/api/flight", "/api/vehicle")

# Reachable without being the operator: the page itself, who is in control, and static reference data
OPEN_PATHS = ("/api/version", "/api/catalog")
OPEN_PREFIXES = ("/api/operator", "/api/param-names/")
# During a replay everything that could send something to a vehicle is refused; these change nothing on a vehicle
REPLAY_OK = ("/api/replay/", "/api/operator", "/api/settings", "/api/observers", "/api/vehicle/connect", "/api/vehicle/disconnect",
             "/api/simulator", "/api/builds", "/api/generate", "/api/export")
REPLAY_NO_GET = ("/api/flight/mission", "/api/flight/fence", "/api/flight/rally", "/api/vehicle/logs")      # downloads transmit too


@app.exception_handler(OSError)
async def disk_error(request: Request, e: OSError):
    """Disk full, read-only, no permission: say so instead of "Internal Server Error"."""
    LANG.set(lang_from_header(request.headers.get("x-gcs-lang")))
    return JSONResponse({"detail": _("The file could not be written or read: {e}", e=e.strerror or type(e).__name__)}, status_code=500)


@app.middleware("http")
async def guard(request: Request, call_next):
    """DNS rebinding / CSRF / network access protection + security headers + operator presence."""
    LANG.set(lang_from_header(request.headers.get("x-gcs-lang")))     # language of server messages
    client = request.client.host if request.client else None
    deny = safety.check_request(request.method, request.url.path, {k.lower(): v for k, v in request.headers.items()}, client)
    if deny:
        # a browser asks for the token itself: any user name, the token as password
        return JSONResponse({"detail": deny[1]}, status_code=deny[0], headers={"WWW-Authenticate": 'Basic realm="GCS", charset="UTF-8"'} if deny[0] == 401 else None)
    # Request body size limit (DoS): the largest legitimate request is a 700-item mission / part list, far below 2 MB
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            size = int(request.headers.get("content-length", "0"))
        except ValueError:
            size = -1
        if size < 0 or size > safety.MAX_BODY_BYTES:
            return JSONResponse({"detail": _("Request body too large (limit {MAX_BODY_BYTES} KiB)", MAX_BODY_BYTES=safety.MAX_BODY_BYTES // 1024)},
                                status_code=413)
        if "content-length" not in request.headers and request.headers.get("transfer-encoding"):
            return JSONResponse({"detail": _("A chunked request body is not accepted")}, status_code=411)
    path, cid = request.url.path, client_id(request.headers.get("x-gcs-client"))
    own_request = request.headers.get(safety.CSRF_HEADER) == "1"
    looking = request.method == "GET" and path in PRESENCE_PATHS and request.query_params.get("observer") != "1" and own_request
    if path.startswith("/api/") and path not in OPEN_PATHS and not path.startswith(OPEN_PREFIXES):
        if not OPERATORS.permit(cid, _armed(), acquire=looking or request.method != "GET"):
            return JSONResponse({"detail": _("Someone else is in control of this ground station")}, status_code=423)
        if REPLAY.active and (path.startswith(REPLAY_NO_GET) if request.method == "GET" else not path.startswith(REPLAY_OK)):
            return JSONResponse({"detail": _("A recording is being played: nothing is sent to a vehicle")}, status_code=409)
    # ?observer=1: monitoring tools/tests read the status but do not count as an "operator screen" (do not keep the heartbeat alive)
    # Only the application's own requests (X-GCS-Request) count as the operator: an <img>/no-cors GET on another site
    # cannot keep the heartbeat alive (RT-03).
    if looking:
        PRESENCE.seen(flight=path == "/api/flight", armed=_armed())
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = safety.CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith("/api/"):
        # UI files: after an update the browser must not run old JS/CSS (half a new version)
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.exception_handler(RequestValidationError)
async def _invalid_request(_request: Request, e: RequestValidationError):
    """What is wrong and where, without the refused value: that may be NaN, nested absurdly deep, or megabytes."""
    return SafeJSON({"detail": [{k: x[k] for k in ("type", "loc", "msg")} for x in e.errors()]}, status_code=422)


def _safe(e: SafetyError):
    raise HTTPException(status_code=e.code, detail={"msg": str(e), "need_confirm": e.need_confirm})


def _view(request: Request, target_mode: str | None = None):
    safety.check_view(request.headers.get("x-gcs-seen-mode"), request.headers.get("x-gcs-seen-age-ms"),
                      FLIGHT.mode, target_mode)


def _check_float32(*values: float) -> None:
    """MAVLink sends 32-bit floats: a larger number cannot be packed. NaN/Inf have their own messages."""
    if any(math.isfinite(v) and abs(v) > 3.4e38 for v in values):
        raise SafetyError(_("The number is too large to be sent to the vehicle"), 422)


def _ask_once(*checks) -> None:
    """The page asks only once and then confirms everything: all questions belong into one message."""
    questions = []
    for check in checks:
        try:
            check()
        except SafetyError as e:
            if not e.need_confirm:
                raise
            questions.append(str(e))
    if questions:
        raise SafetyError("; ".join(questions), need_confirm=True)


def _param(*names: str) -> float | None:
    """The first of these parameters the vehicle has. NaN/Inf count as unknown: every comparison with NaN is false, so as an altitude
    limit it would let any altitude through."""
    value = next((VEHICLE.params[n] for n in names if n in VEHICLE.params), None)
    return value if value is not None and math.isfinite(value) else None


def _fence_on() -> bool:
    """In flight: FENCE_AUTOENABLE switches it on when the vehicle arms or takes off."""
    return (_param("FENCE_ENABLE") or 0) >= 1 or (_param("FENCE_AUTOENABLE") or 0) >= 1


def _alt_limit() -> float | None:
    if _fence_on() and int(_param("FENCE_TYPE") or 0) & 1:
        limit = _param("FENCE_ALT_MAX")
        if limit is None or not 0 < limit <= MAX_FENCE_ALT_M:          # no limit that somebody chose
            return None
        if _param("FENCE_ALT_MAX_TP") == 0:                            # counted from sea level
            return max(1.0, limit - FLIGHT.home["alt"]) if FLIGHT.home else None
        return limit
    return None


def _fence_radius() -> float | None:
    """Of the circle around home, if the vehicle watches it."""
    if _fence_on() and int(_param("FENCE_TYPE") or 0) & 2:
        radius = _param("FENCE_RADIUS")
        return radius if radius is not None and radius > 0 else None
    return None


FENCE_POLYGONS, FENCE_FLYING = 4, 7          # bits of FENCE_TYPE; 8, the lowest altitude, the vehicle switches on itself after the takeoff


def _watch_fence() -> str | None:
    """New types of a fence that is already on: ArduPilot takes them over only when FENCE_ENABLE changes, and flew through a circle that
    was added later. This command makes it watch them without switching the fence off in between. -> what the operator has to know"""
    types = int(_param("FENCE_TYPE") or 0) & FENCE_FLYING
    if (_param("FENCE_ENABLE") or 0) < 1 or not types:
        return None
    for _i in range(4):
        try:
            FLIGHT.command(M.MAV_CMD_DO_FENCE_ENABLE, 1, types)
            return None
        except VehicleError:                   # e.g. shapes that were just written and are not loaded yet
            time.sleep(0.5)
    return _("the vehicle does NOT watch the new fence type yet: write the fence shapes to the vehicle, or switch the fence off and on again")


def _home() -> dict | None:
    """Home, or where the vehicle is now while it has none: distances are checked in both cases."""
    t = FLIGHT.t
    here = {"lat": t["lat"], "lon": t["lon"], "alt": None} if t.get("lat") and t.get("lon") else None
    return FLIGHT.home or here


def _armed() -> bool:
    """Armed for real: a recording of an armed vehicle must not block the settings."""
    return VEHICLE.armed and not REPLAY.active


def _params_complete() -> bool:
    return VEHICLE.param_count > 0 and not VEHICLE.params_loading and len(VEHICLE.params) >= VEHICLE.param_count


class StrictModel(BaseModel):
    """Request bodies are validated strictly: true/false does not pass as a number, nor "1" as a bool (safety flags)."""
    model_config = ConfigDict(strict=True)


def _plain(value, depth: int = 20):
    """Free-form part data that can be calculated with, stored and read again: no absurd nesting, numbers or half characters."""
    if isinstance(value, str):
        value.encode()                      # UnicodeEncodeError is a ValueError
    elif isinstance(value, (int, float)):
        if abs(value) > 1e300:
            raise ValueError("number too large")
    elif isinstance(value, (dict, list)):
        if not depth:
            raise ValueError("nested too deeply")
        for x in (*value, *value.values()) if isinstance(value, dict) else value:
            _plain(x, depth - 1)
    return value


class Parts(StrictModel):
    """A request with a part list."""

    @field_validator("name", "components", "options", check_fields=False)
    @classmethod
    def _check_plain(cls, v):
        return _plain(v)


class Build(Parts):
    """The part list of a drone + its properties."""
    firmware: str | None = Field(None, pattern=r"^\d{1,2}\.\d{1,2}(\.\d{1,3})?$")   # None -> from the connected vehicle / default
    name: str = Field("", max_length=80)
    components: dict[str, list[dict] | dict | None] = Field(default_factory=dict)   # category -> instance list
    options: dict = Field(default_factory=dict)


BAUDS = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 111100, 115200, 230400, 256000, 460800, 500000, 921600, 1500000, 2000000)


class ConnectReq(StrictModel):
    url: str = Field("udpin:127.0.0.1:14551", min_length=1, max_length=200)
    baud: StrictInt = 115200

    @field_validator("baud")
    @classmethod
    def _baud(cls, v):
        if v not in BAUDS:
            raise ValueError(_("unsupported baud rate: {v}", v=v))
        return v


PARAM_NAME = r"^[A-Za-z][A-Za-z0-9_]{0,15}$"     # ArduPilot parameter name: at most 16 characters


class WriteItem(StrictModel):
    name: str = Field(pattern=PARAM_NAME)
    value: float
    bits: StrictInt | None = None


class WriteReq(StrictModel):
    params: list[WriteItem]


def _err(e: Exception, code: int = 400):
    raise HTTPException(status_code=code, detail=str(e))


# ----------------------------------------------------------------- catalog
@app.get("/api/catalog")
def get_catalog():
    cat = catalog.load_catalog()
    return {**cat, "versions": versions.available_versions(), "default_version": versions.DEFAULT_VERSION}


@app.get("/api/param-names/{version}")
def param_names(version: str):
    """For auto-completion in the custom parameter field: [[name, title], ...]"""
    try:
        meta = versions.metadata(versions.closest_version(version))
    except ValueError as e:
        _err(e, 422)
    return [[k, v.get("h", "")] for k, v in sorted(meta.items())]


# ----------------------------------------------------------------- generation
@app.post("/api/generate")
def generate(build: Build):
    return _generated(build)


def _generated(build: Build, for_file: bool = False) -> dict:
    """for_file: the parameters go to the real aircraft, so nothing of a running simulation may be in them."""
    simulated = SIM.linked(VEHICLE.url)
    linked = VEHICLE.connected and not (simulated and for_file)
    fw = build.firmware or (VEHICLE.fw_version if linked else None)
    result = rules.generate(build.components, build.options, fw)

    have_vehicle = linked and bool(VEHICLE.params)
    if have_vehicle and VEHICLE.kind != result["vehicle"]:
        have_vehicle = False              # nothing of this build may be written to the other firmware
        result["alerts"].insert(0, {"level": "critical", "blocking": False, "step": "frame",
                                    "msg": _("The connected vehicle runs {a}, this build is for {b}: it cannot be written to this vehicle",
                                             a=versions.FIRMWARE[VEHICLE.kind], b=result["firmware"])})
    for p in result["params"]:
        cur = VEHICLE.params.get(p["name"]) if have_vehicle else None
        if simulated and have_vehicle:
            value, why = adapt(p["name"], p["value"], SIM.plan.keep_outputs)
            if why:
                p["simulated"] = why
                if value is None:
                    p.update(current=cur, status="kept")
                    continue
                p["value"], p["bits"] = value, None
        if p["bits"] is not None and cur is not None and math.isfinite(cur):
            p["value"] = float(int(cur) | p["bits"])
        p["current"] = cur
        if not have_vehicle:
            p["status"] = "offline"
        elif cur is None:
            p["status"] = "missing"
        else:
            p["status"] = "same" if same_value(cur, p["value"]) else "changed"
    if simulated and SIM.busy is False and _other_airframe(build):
        result["alerts"].append({"level": "caution", "blocking": False, "step": "frame",
                                 "msg": _("The simulation runs with the airframe it was started with; restart it to fly this build")})
    result["vehicle"] = have_vehicle
    return result


def _other_airframe(build: Build) -> bool:
    try:
        plan, _result = make_plan(build.components, build.options, None)
    except SimError:
        return True
    return (plan.vehicle, plan.model, plan.gps, plan.physics) != (SIM.plan.vehicle, SIM.plan.model, SIM.plan.gps, SIM.plan.physics)


@app.post("/api/export", response_class=PlainTextResponse)
def export(build: Build):
    result = _generated(build, for_file=True)
    if result["errors"]:
        _err(ValueError("; ".join(result["errors"])))
    header = (f"GCS Parts Configurator — {build.name or 'unnamed build'}\n"
              f"Target: {result['firmware']} {result['version']}\n"
              "Mission Planner / MAVProxy / QGC can load it with 'Load from file'")
    text = paramfile.dumps({p["name"]: p["value"] for p in result["params"]}, header)
    fname = re.sub(r"[^\w.-]+", "_", build.name or "gcs") + ".param"
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]", "_", fname)            # a header holds plain letters only; the real name goes along encoded
    full = "" if ascii_name == fname else f"; filename*=UTF-8''{quote(fname)}"
    return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="{ascii_name}"{full}'})


# ----------------------------------------------------------------- saved builds
def _build_path(name: str) -> Path:
    safe = platform_files.portable_stem(re.sub(r"[^\w.-]+", "_", name).strip("_"))
    if not safe or len(name) > 80 or len(safe.encode("utf-8")) > 240:         # 255 bytes is the limit of the file system
        _err(ValueError(_("Invalid build name")))
    return BUILDS_DIR / f"{safe}.json"


def _read_build(path: Path) -> dict | None:
    """None: the file is damaged or not a build."""
    try:
        b = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return b if isinstance(b, dict) else None


def _stored_name(path: Path) -> str | None:
    """The name inside the file: "Quad 5" and "Quad_5" (on Windows also "quad 5") lead to the same file."""
    n = (_read_build(path) or {}).get("name")
    return n if isinstance(n, str) and n else None


@app.get("/api/builds")
def list_builds():
    platform_files.private_dir(BUILDS_DIR)
    return sorted(_stored_name(p) or p.stem for p in BUILDS_DIR.glob("*.json"))


@app.get("/api/builds/{name:path}")
def get_build(name: str):
    path = _build_path(name)
    if not path.exists() or (_stored_name(path) or name) != name:
        _err(FileNotFoundError(name), 404)
    build = _read_build(path)
    if build is None:
        _err(ValueError(_("The saved build {name} is damaged and cannot be opened", name=name)), 422)
    return build


@app.put("/api/builds/{name:path}")
def save_build(name: str, build: Build):
    build.name = name
    p = _build_path(name)
    other = _stored_name(p) if p.exists() else None
    if other and other != name:
        _err(ValueError(_("The name is too similar to the saved build {other}, which would be overwritten: choose another name", other=other)), 409)
    platform_files.write_private(p, build.model_dump_json(indent=2))      # readable only by the owner (multi-user PC)
    return {"ok": True}


@app.delete("/api/builds/{name:path}")
def delete_build(name: str):
    p = _build_path(name)
    if (_stored_name(p) or name) == name:
        platform_files.unlink(p)
    return {"ok": True}


# ----------------------------------------------------------------- vehicle
@app.get("/api/vehicle")
def vehicle_status():
    return _vehicle_status()


@app.post("/api/vehicle/connect")
def vehicle_connect(req: ConnectReq):
    try:
        SIM.stop()
        _open_link(req.url, req.baud)
    except (VehicleError, OSError) as e:
        _err(e)
    return _vehicle_status()


MAX_FENCE_ALT_M = 10_000.0
PARAMS_WAIT_S = 15.0          # the page waits 30 s for the whole answer


def _forget_vehicle() -> None:
    PRESENCE.new_vehicle()
    FLIGHT.reset()
    TRAFFIC.clear()


def _open_link(url: str, baud: int = 115200, wanted=None) -> None:
    REPLAY.stop()          # before the link opens: recorded and live data never mix
    conn = VEHICLE.connect(url, baud, wanted=wanted, forget=_forget_vehicle)
    FLIGHT.ensure_streams()
    failed = []

    def load():
        try:
            VEHICLE.fetch_params()
        except VehicleError as e:
            failed.append(e)
    start_thread(load).join(PARAMS_WAIT_S)       # a slow radio link: it goes on in the background, the screen says so
    if failed:
        raise failed[0]
    if VEHICLE.conn is not conn:
        raise VehicleError(_("The connection was closed or changed meanwhile, stopped"))


def _open_simulator(url: str) -> None:
    """A simulator that was stopped meanwhile must not close the link of the vehicle connected after it."""
    _open_link(url, wanted=lambda: bool(url) and SIM.url == url)


def _vehicle_status() -> dict:
    return {**VEHICLE.status(), "simulator": SIM.status(), "simulated": SIM.linked(VEHICLE.url)}


# ----------------------------------------------------------------- simulator
class SimReq(Parts):
    components: dict = Field(default_factory=dict)
    options: dict = Field(default_factory=dict)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    alt: float = Field(0, ge=-500, le=6000)
    fresh: bool = False


@app.get("/api/simulator")
def simulator_status():
    return {**SIM.status(), "installed": {k: find_program(k) is not None for k in versions.FIRMWARE}}


@app.post("/api/simulator/start")
def simulator_start(req: SimReq):
    """Never next to a vehicle: commands meant for the simulation must not be able to reach a real one."""
    if VEHICLE.conn is not None and SIM.owned(VEHICLE.url) and not SIM.running:      # the link of a simulator that has ended
        VEHICLE.disconnect()
        VEHICLE.reset_state()
    if VEHICLE.conn is not None and not REPLAY.active:
        _err(SimError(_("A vehicle is connected: disconnect it first, then start the simulation")), 409)
    try:
        home = None if req.lat is None or req.lon is None else (req.lat, req.lon, req.alt)
        SIM.start(req.components, req.options, None, _open_simulator, home, req.fresh)
    except SimError as e:
        _err(e, 409)
    return SIM.status()


@app.post("/api/simulator/stop")
def simulator_stop():
    if SIM.owned(VEHICLE.url) or SIM.busy:          # owned: also when the program has crashed, its link would block the next start
        VEHICLE.disconnect()
        VEHICLE.reset_state()
    SIM.stop()
    return SIM.status()


@app.get("/api/version")
def api_version():
    """Application version (VERSION file) and git build info."""
    return version_info()


@app.get("/api/vehicle/ports")
def vehicle_ports():
    """Serial ports (USB autopilot, SiK/RFD telemetry radio). Like the port list in Mission Planner."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        if (p.hwid or "n/a") == "n/a" and not p.vid:      # ports that are not real, such as empty /dev/ttyS* on the motherboard
            continue
        desc = " ".join(x for x in (p.description, p.manufacturer) if x and x != "n/a")
        out.append({"device": p.device, "description": desc or p.device,
                    "hint": "autopilot" if any(k in (desc or "").lower() for k in ("ardupilot", "cube", "pixhawk", "px4", "fmu", "matek", "kakute", "speedybee"))
                    else "telemetry" if any(k in (desc or "").lower() for k in ("ftdi", "cp210", "sik", "rfd", "ch340", "pl2303")) else ""})
    return sorted(out, key=lambda x: (x["hint"] == "", x["device"]))


@app.post("/api/vehicle/disconnect")
def vehicle_disconnect():
    REPLAY.stop()
    VEHICLE.disconnect()
    VEHICLE.reset_state()
    SIM.stop()
    return _vehicle_status()


@app.post("/api/vehicle/refresh")
def vehicle_refresh():
    try:
        VEHICLE.fetch_params()
    except VehicleError as e:
        _err(e)
    return _vehicle_status()


@app.post("/api/vehicle/write")
def vehicle_write(req: WriteReq):
    try:
        if VEHICLE.params_loading:
            raise VehicleError(_("Loading parameters — no bulk write before the full list has arrived"))
        if not all(math.isfinite(p.value) for p in req.params):
            raise VehicleError(_("One of the values is not a number (NaN/Inf)"))
        for p in req.params:
            safety.check_never_written(p.name)
        wanted, kept = [p.model_dump() for p in req.params], []
        if SIM.linked(VEHICLE.url):
            todo = []
            for p in wanted:
                value, why = adapt(p["name"], p["value"], SIM.plan.keep_outputs)
                if why:
                    kept.append({"name": p["name"], "wanted": p["value"], "value": value, "reason": why})
                if value is not None:
                    todo.append({**p, "value": value, "bits": None if why else p.get("bits")})
            wanted = todo
        job = VEHICLE.start_write(wanted, kept)
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)
    return job.as_dict()


@app.get("/api/vehicle/jobs/{job_id}")
def vehicle_job(job_id: str):
    job = VEHICLE.jobs.get(job_id)
    if not job:
        _err(KeyError(job_id), 404)
    return job.as_dict()


@app.post("/api/vehicle/reboot")
def vehicle_reboot():
    def send():
        try:
            FLIGHT.command(mavutil.mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, 1)
        except NoAnswer:
            raise VehicleError(_("{name} was sent, but nothing arrives from the vehicle: it may have received it or not", name=_("Reboot"))) from None
    try:
        VEHICLE.reboot(send)
    except VehicleError as e:
        _err(e)
    return {"ok": True}


@app.get("/api/vehicle/backups/{name}")
def vehicle_backup(name: str):
    path = BACKUP_DIR / Path(name).name
    if len(name) > 100 or platform_files.reserved_name(path.name) or not path.is_file():
        _err(FileNotFoundError(name), 404)
    return FileResponse(path, filename=path.name)


# ----------------------------------------------------------------- web interface
# ----------------------------------------------------------------- flight screen
class ModeReq(StrictModel):
    mode: str


class ArmReq(StrictModel):
    arm: StrictBool
    confirm: StrictBool = False


class ConfirmReq(StrictModel):
    confirm: StrictBool = False


class AltReq(StrictModel):
    alt: float = 10
    confirm: StrictBool = False


class GotoReq(StrictModel):
    lat: float
    lon: float
    alt: float
    confirm: StrictBool = False


class MissionReq(StrictModel):
    items: list[dict]
    confirm: StrictBool = False


class EmergencyReq(StrictModel):
    confirm: str = ""


def _fly(fn, *a):
    try:
        return {"ok": True, "result": fn(*a)}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


def _check_limits_known(confirm: bool) -> None:
    if not confirm and VEHICLE.connected and not _params_complete():
        raise SafetyError(_("The parameter list is incomplete: the limits and failsafes of the vehicle are not known here. ARM it anyway?"), need_confirm=True)


def _recorded_link() -> dict:
    """As it was in the flight: also when the link was lost."""
    age = REPLAY.silence()
    return {"connected": age < LINK_LOST_S, "link_age_s": round(age, 1)}


def _observer_view() -> dict:
    """The flight screen of an observer: the same picture, without anything about keys, settings or the operator."""
    st = FLIGHT.state(request_streams=False)
    st.update(link_age_s=VEHICLE.link_age(), operator_present=PRESENCE.active(), traffic=TRAFFIC.state(FLIGHT.t), replay=REPLAY.status(),
              params_complete=True, params_loading=False, other_gcs=[], other_vehicles=[], signing=None, gcs_failsafe=None, link=None, recording=None)
    if REPLAY.active:
        st.update(_recorded_link())
    return st


DOOR.views.update({
    "/api/flight": _observer_view,
    "/api/flight/status": FLIGHT.status_values,
    "/api/flight/mission": lambda: FLIGHT.last_mission or {"items": [], "home": None},
    "/api/vehicle": lambda: {"connected": VEHICLE.connected, "armed": VEHICLE.armed, "firmware": VEHICLE.fw_version},
})


@app.get("/api/flight")
def flight_state():
    st = FLIGHT.state()
    st["traffic"] = TRAFFIC.state(FLIGHT.t)
    st["link"] = VEHICLE.link_stats()
    st["recording"] = VEHICLE.recorder.status()
    st["replay"] = REPLAY.status()
    st["observers"] = len(DOOR.sessions()) if DOOR.port_open is not None else None
    st["link_age_s"] = VEHICLE.link_age()
    st["operator_present"] = PRESENCE.active()
    st["heartbeat_suspended"] = VEHICLE.conn is not None and not PRESENCE.active()
    st["other_gcs"] = VEHICLE.other_gcs_ids()
    st["system_id"], st["other_vehicles"] = VEHICLE.target_system or None, VEHICLE.other_vehicle_ids()
    st["params_complete"], st["params_loading"] = _params_complete(), VEHICLE.params_loading
    st["autopilot"] = versions.FIRMWARE[VEHICLE.kind]
    st["simulated"] = SIM.linked(VEHICLE.url)
    st["signing"] = VEHICLE.signing_status() if VEHICLE.conn else None
    fs = _param("FS_GCS_ENABLE", "FS_GCS_ENABL")      # copter, plane
    sid = _param("MAV_GCS_SYSID", "SYSID_MYGCS")
    last = max(int(sid or 0), int(_param("MAV_GCS_SYSID_HI") or 0))              # a range; below the first ID it means nothing
    st["gcs_failsafe"] = None if fs is None else {
        "enabled": int(fs) != 0, "watched_sysid": None if sid is None else int(sid), "watched_last": last, "our_sysid": SOURCE_SYSTEM,
        "watches_us": sid is not None and int(sid) <= SOURCE_SYSTEM <= last}
    if REPLAY.active:          # show the recorded state as if it were live; "replay" marks it
        st.update(_recorded_link(), heartbeat_suspended=False)
    return st


class CommandReq(StrictModel):
    command: int
    params: list[float] = Field(default_factory=list)
    confirm: StrictBool = False


class ParamReq(StrictModel):
    name: str = Field(pattern=PARAM_NAME)
    value: float
    confirm: StrictBool = False


@app.get("/api/flight/status")
def flight_status():
    return FLIGHT.status_values()


@app.post("/api/flight/command")
def flight_command(r: CommandReq, request: Request):
    """General MAVLink COMMAND_LONG (servo, relay, calibration, gimbal, speed, home position...)."""
    try:
        fn = (_param(f"SERVO{int(r.params[0])}_FUNCTION")
              if r.command == 183 and r.params and math.isfinite(r.params[0]) else None)
        safety.check_command(r.command, r.params[:7], VEHICLE.armed, fn)
        if r.command not in (246, 241, 42424, 42425, 42426, 42429):   # maintenance commands are forbidden while ARMED anyway
            _view(request)
        if VEHICLE.params_loading:
            raise SafetyError(_("Loading parameters — commands are enabled once the full list has arrived"))
        _check_float32(*r.params[:7])
        if r.command == safety.CMD_SET_HOME:
            # missing ones would be sent as 0: home (and RTL) somewhere else or at sea level. 1: the current position, no coordinates needed
            if r.params[:1] != [1] and len(r.params) < 7:
                raise SafetyError(_("The home position needs latitude, longitude and altitude"), 422)
            t = FLIGHT.t
            safety.check_set_home(r.params, (t["lat"], t["lon"]) if t.get("lat") is not None else None, r.confirm)
    except SafetyError as e:
        _safe(e)
    if r.command == safety.CMD_SET_HOME:
        if r.params[0] == 1:
            return _fly(FLIGHT.set_home_here)
        return _fly(lambda: FLIGHT.command_at(r.command, *r.params[4:7], *r.params[:4], frame=M.MAV_FRAME_GLOBAL))
    if r.command in safety.CALIBRATION_CMDS:
        return _fly(FLIGHT.calibrate, r.command, *r.params[:7])
    return _fly(FLIGHT.command, r.command, *r.params[:7])


class SpeedReq(StrictModel):
    speed: float


@app.post("/api/flight/speed")
def flight_speed(r: SpeedReq, request: Request):
    try:
        _view(request)
        if VEHICLE.params_loading:
            raise SafetyError(_("Loading parameters — commands are enabled once the full list has arrived"))
        if not (math.isfinite(r.speed) and 0 < r.speed <= 200):
            raise SafetyError(_("Enter a positive value"), 422)
        lo, hi = _param("AIRSPEED_MIN", "ARSPD_FBW_MIN"), _param("AIRSPEED_MAX", "ARSPD_FBW_MAX")
        if VEHICLE.kind == "plane" and lo is not None and hi is not None and not lo <= r.speed <= hi:
            raise SafetyError(_("This plane flies between {lo:g} and {hi:g} m/s (AIRSPEED_MIN, AIRSPEED_MAX)", lo=lo, hi=hi), 422)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.change_speed, r.speed)


@app.get("/api/vehicle/params")
def vehicle_params():
    v = versions.closest_version(VEHICLE.fw_version) if VEHICLE.fw_version else versions.DEFAULT_VERSION
    meta = versions.metadata(v, VEHICLE.kind)
    return [{"name": k, "value": val, **{x: meta.get(k, {}).get(x) for x in ("h", "u", "r", "v", "b", "rb", "d")}}
            for k, val in sorted(VEHICLE.params.items())]


@app.post("/api/vehicle/param")
def vehicle_param(r: ParamReq):
    try:
        if not VEHICLE.connected:
            raise VehicleError(_("Vehicle not connected"))
        _check_float32(r.value)
        name = r.name.upper()
        if name not in VEHICLE.params:
            raise SafetyError(_("{name}: the vehicle has no such parameter", name=name), 404)
        v = versions.closest_version(VEHICLE.fw_version) if VEHICLE.fw_version else versions.DEFAULT_VERSION
        safety.check_param_write(name, r.value, VEHICLE.armed, versions.metadata(v, VEHICLE.kind).get(name), r.confirm,
                                 _params_complete() or VEHICLE.params_known)
        out = {"name": name, "value": VEHICLE.set_param(name, r.value)}
        if name == "FENCE_TYPE" and (warning := _watch_fence()):
            out["warning"] = f"{name}: {warning}"
        return out
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.get("/api/flight/commands")
def flight_commands():
    words = lambda fields: {k: _(x) for k, x in fields.items()}                      # noqa: E731
    return {str(k): {"name": n, "params": words(p), "pos": pos, "here": k in safety.HERE,
                     **({"plane": words(PLANE_FIELDS[k])} if k in PLANE_FIELDS else {}),
                     **({"only": "copter"} if k in COPTER_ONLY else {"only": "plane"} if k in PLANE_ONLY else {})}
            for k, (n, p, pos) in MISSION_COMMANDS.items()}


class SeqReq(StrictModel):
    seq: int


@app.post("/api/flight/mission/current")
def mission_current(r: SeqReq, request: Request):
    try:
        _view(request)
        last = FLIGHT.mission_total()
        last = 65535 if last is None else last
        if not 1 <= r.seq <= last:
            raise SafetyError(_("WP {seq} is not in the mission (1..{last})", seq=r.seq, last=last), 422)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.set_current, r.seq)


@app.post("/api/flight/mode")
def flight_mode(r: ModeReq, request: Request):
    try:
        _view(request, r.mode)
        if r.mode == "AUTO":
            FLIGHT.whole_mission()
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)
    return _fly(FLIGHT.set_mode, r.mode)


@app.post("/api/flight/arm")
def flight_arm(r: ArmReq, request: Request):
    try:
        if r.arm:
            _view(request)
            if VEHICLE.params_loading:
                raise SafetyError(_("Loading parameters — cannot ARM until this is complete"))
            _check_limits_known(r.confirm)
    except SafetyError as e:
        _safe(e)
    # DISARM is sent plainly: if the vehicle is flying ArduPilot refuses; it is never escalated to a forced one
    return _fly(FLIGHT.arm, r.arm)


EMERGENCY_PHRASE = "STOP MOTORS"


@app.post("/api/flight/emergency-stop")
def flight_emergency_stop(r: EmergencyReq):
    """Forced disarm (21196): the motors stop in the air and the vehicle falls. Only if the phrase is typed exactly."""
    if r.confirm != EMERGENCY_PHRASE:
        _safe(SafetyError(_("The emergency stop needs the confirmation phrase: '{EMERGENCY_PHRASE}'", EMERGENCY_PHRASE=EMERGENCY_PHRASE), 422))
    return _fly(FLIGHT.arm, False, True)


@app.post("/api/flight/takeoff")
def flight_takeoff(r: AltReq, request: Request):
    try:
        _view(request)
        _check_float32(r.alt)
        if VEHICLE.params_loading:
            raise SafetyError(_("Loading parameters — takeoff on hold"))
        _ask_once(lambda: safety.check_takeoff_alt(r.alt, _alt_limit(), r.confirm), lambda: _check_limits_known(r.confirm or VEHICLE.armed))
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.takeoff, r.alt)


LOW_TRANSITION_M = 15.0          # a QuadPlane sank from 5 m to 2.7 m while it gathered speed, and once hit the ground


def _check_transition(alt: float, confirm: bool) -> None:
    """To a target a QuadPlane does not go hovering: it changes to forward flight at once, also in the middle of a takeoff."""
    now = FLIGHT.t.get("alt")
    low = min(alt, now if now is not None else alt)
    if VEHICLE.vtol and low < LOW_TRANSITION_M and not confirm:
        raise SafetyError(_("This aircraft flies to the target like an aeroplane, and it can sink by several metres when it changes from hovering. "
                            "{low:.0f} m is too low for that: climb to at least {limit:g} m first. Send it anyway?", low=low, limit=LOW_TRANSITION_M), need_confirm=True)


def _check_goto_alt(alt: float, confirm: bool) -> None:
    limit = _alt_limit() or 120            # as for the takeoff
    if alt > limit and not confirm:
        raise SafetyError(_("Target altitude {alt:g} m, limit {limit:g} m — please confirm", alt=alt, limit=limit), need_confirm=True)


@app.post("/api/flight/goto")
def flight_goto(r: GotoReq, request: Request):
    try:
        _view(request)
        _check_float32(r.alt)
        if not math.isfinite(r.alt) or r.alt < 1:
            raise SafetyError(_("The target altitude must be at least 1 m"), 422)
        t = FLIGHT.t
        _ask_once(lambda: safety.check_far("goto", (t["lat"], t["lon"]) if t.get("lat") is not None else None, (r.lat, r.lon), r.confirm),
                  lambda: safety.check_circle_fence(FLIGHT.home, (r.lat, r.lon), _fence_radius(), r.confirm), lambda: _check_goto_alt(r.alt, r.confirm),
                  lambda: _check_transition(r.alt, r.confirm))
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.goto, r.lat, r.lon, r.alt)


@app.post("/api/flight/altitude")
def flight_altitude(r: AltReq, request: Request):
    """Another altitude in GUIDED, without a new target."""
    try:
        _view(request)
        _check_float32(r.alt)
        if not math.isfinite(r.alt) or r.alt < 1:
            raise SafetyError(_("The target altitude must be at least 1 m"), 422)
        _check_goto_alt(r.alt, r.confirm)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.change_altitude, r.alt)


@app.post("/api/flight/mission/start")
def flight_mission_start(request: Request, r: ConfirmReq | None = None):
    try:
        _view(request)
        if VEHICLE.params_loading and not VEHICLE.armed:          # it arms the vehicle; in flight it only changes the mode
            raise SafetyError(_("Loading parameters — cannot ARM until this is complete"))
        _check_limits_known(VEHICLE.armed or bool(r and r.confirm))
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.start_mission)


@app.get("/api/flight/mission")
def mission_download():
    r = _fly(FLIGHT.download_mission)
    FLIGHT.remember(r["result"])
    return r


@app.get("/api/flight/mission/known")
def mission_known():
    """What is on the vehicle as far as it was read or written here, without asking the vehicle: for the list "Go to this WP"."""
    m, total = FLIGHT.last_mission, FLIGHT.mission_total()
    commands = [i["command"] for i in m["items"]] if m else None
    return {"total": total, "commands": commands if commands is not None and total in (None, len(commands)) else None}


# Which parameters of a mission item ArduPilot stores and gives back (AP_Mission.cpp: mavlink_int_to_mission_cmd, mission_cmd_to_mavlink_int);
# the others come back as 0 or with a fixed value. DECIMAL ones are floats, the rest is cut to a whole number.
KEPT_PARAMS = {16: ("p1",), 17: ("p3",), 18: ("p1", "p3"), 19: ("p1",), 21: ("p1",), 22: ("p1",), 31: ("p2",), 82: ("p1",), 92: ("p1",),
               93: ("p1", "p2", "p3", "p4"), 94: ("p1",), 112: ("p1",), 114: ("p1",), 115: ("p1", "p2", "p3", "p4"), 177: ("p1", "p2"),
               178: ("p1", "p2"), 181: ("p1", "p2"), 182: ("p1", "p2", "p3"), 183: ("p1", "p2"), 184: ("p1", "p2", "p3", "p4"),
               205: ("p1", "p2", "p3"), 206: ("p1",), 207: ("p1",), 208: ("p1",), 211: ("p1", "p2"), 215: ("p1",),
               85: ("p1",), 203: ("p1", "p2", "p3", "p4"), 212: ("p1",), 218: ("p1", "p2"), 223: ("p1", "p2", "p3"), 3000: ("p1",)}
DECIMAL_PARAMS = {(93, "p1"), (94, "p1"), (112, "p1"), (114, "p1"), (115, "p1"), (115, "p2"), (178, "p2"), (182, "p3"), (184, "p4"), (223, "p3"),
                  (205, "p1"), (205, "p2"), (205, "p3"), (206, "p1")}


def _params_equal(cmd: int, x: dict, y: dict) -> bool:
    # ArduPlane keeps no waiting time at a waypoint, but the two distances (up to 255 m)
    for k in ("p2", "p3") if cmd == 16 and VEHICLE.kind == "plane" else KEPT_PARAMS.get(cmd, ()):
        a, b = float(x.get(k) or 0), float(y.get(k) or 0)
        if cmd == 16 and VEHICLE.kind == "plane":
            a = min(a, 255)
        if (cmd, k) in DECIMAL_PARAMS:
            same = abs(a - b) <= 0.02 + 1e-6 * abs(a)
        elif cmd == 18 and k == "p3" and abs(a) > 255:       # a large radius is stored in steps of 10 m
            same = abs(a - b) < 10
        else:
            same = abs(a - b) < 1
        if not same:
            return False
    return True


def _items_equal(a: list[dict], b: list[dict]) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        cmd = int(x.get("command", 16))
        if cmd != int(y.get("command", 16)) or not _params_equal(cmd, x, y):
            return False
        if cmd in safety.NUMBERS_XY and any(abs(float(x.get(k) or 0) - float(y.get(k) or 0)) >= 1 for k in ("lat", "lon")):
            return False
        if cmd not in safety.KEEPS_POSITION:         # the vehicle gives back 0
            continue
        for k, tol in (("lat", 1e-6), ("lon", 1e-6), ("alt", 0.05)):
            if abs(float(x.get(k, 0) or 0) - float(y.get(k, 0) or 0)) > tol:
                return False
        if cmd in MISSION_COMMANDS and MISSION_FRAMES.get(x.get("frame", 3)) != MISSION_FRAMES.get(y.get("frame", 3)):
            return False
    return True


@app.post("/api/flight/mission")
def mission_upload(r: MissionReq):
    try:
        if not VEHICLE.connected:
            raise VehicleError(_("Vehicle not connected"))
        if VEHICLE.params_loading:         # the altitude limit of the fence may not be known yet
            raise SafetyError(_("Loading parameters — the mission can be written once the full list has arrived"))
        nopos = {k for k, (_, _, pos) in MISSION_COMMANDS.items() if not pos}
        sensor = (_param("RNGFND1_TYPE") or 0) >= 1
        terrain_ok = sensor or (_param("TERRAIN_ENABLE") or 0) >= 1 or "TERRAIN_ENABLE" not in VEHICLE.params
        warnings: list[str] = []

        flown = VEHICLE.armed and FLIGHT.mode == "AUTO"
        # it goes on to the end of its leg and then hovers there
        gone = (_("the vehicle is flying item {k}, which the new mission does not have: it will wait in AUTO until you choose \"Go to this WP\" or \"Restart mission\"",
                  k=FLIGHT.t["wp_current"]) if flown and (FLIGHT.t.get("wp_current") or 0) > len(r.items) else None)

        def being_flown():
            if flown and not r.confirm:
                raise SafetyError("; ".join([_("The vehicle is flying an AUTO mission: confirm to change the mission in flight"), *([gone] if gone else [])]), need_confirm=True)
        _ask_once(lambda: warnings.extend(safety.check_mission(r.items, _home(), r.confirm, _alt_limit(), nopos or None, terrain_ok, sensor,
                                                               _fence_radius() if FLIGHT.home else None)), being_flown)
        warnings.extend([gone] if gone else [])
        n = FLIGHT.upload_mission(r.items)
        try:   # after the upload read the mission back from the vehicle and compare
            back = FLIGHT.download_mission()["items"]
            verified = _items_equal(r.items, back)
            FLIGHT.remember({"items": back, "home": FLIGHT.home})
        except VehicleError:
            verified = False
            FLIGHT.remember(None)              # observers must not see the replaced one
        return {"ok": True, "result": n, "verified": verified, "warnings": warnings}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.delete("/api/flight/mission")
def mission_clear(confirm: bool = False):
    if VEHICLE.armed and FLIGHT.mode == "AUTO" and not confirm:
        _safe(SafetyError(_("The vehicle is flying an AUTO mission: confirm to delete the mission"), need_confirm=True))
    r = _fly(FLIGHT.clear_mission)
    FLIGHT.remember(None)
    return r


# ---------------------------------------------------------------- geofence / rally (MAVLink mission types 1 and 2)
class GeoItem(StrictModel):
    command: StrictInt
    lat: float
    lon: float
    p1: float = 0
    alt: float = 0
    frame: StrictInt = 3          # of a rally point: 3 above home, 0 above sea level, 10 above the ground


class GeoReq(StrictModel):
    items: list[GeoItem] = Field(max_length=500)
    confirm: StrictBool = False


def _geo_equal(a: list[dict], b: list[dict]) -> bool:
    return len(a) == len(b) and all(
        int(x["command"]) == int(y["command"]) and abs(x["lat"] - y["lat"]) < 1e-6 and abs(x["lon"] - y["lon"]) < 1e-6
        and abs(float(x.get("p1", 0)) - float(y.get("p1", 0))) < 0.05
        and (int(x["command"]) != safety.RALLY_POINT          # rally altitudes are stored in whole metres; a fence has none
             or (abs(float(x.get("alt", 0)) - float(y.get("alt", 0))) < 1
                 and MISSION_FRAMES.get(y.get("frame", 3)) == MISSION_FRAMES.get(x.get("frame", 3))))
        for x, y in zip(a, b))


def _geo_upload(r: GeoReq, mt: int, check):
    try:
        if not VEHICLE.connected:
            raise VehicleError(_("Vehicle not connected"))
        items = [i.model_dump() for i in r.items]
        warnings = check(items, _home())
        if VEHICLE.armed and not r.confirm:
            changed = (_("Geofence") if mt == 1 else _("Rally points")) + _(" are being changed in flight — please confirm")
            raise SafetyError("; ".join([changed, *warnings]), need_confirm=True)
        if warnings and not r.confirm:
            raise SafetyError("; ".join(warnings), need_confirm=True)
        if not items:
            FLIGHT.clear_mission(mt)
            n = 0
        else:
            n = FLIGHT.upload_mission(items, mt)
        if mt == 1:
            FLIGHT.fence = items
        try:
            back = FLIGHT.download_mission(mt)["items"] if items else []
            verified = _geo_equal(items, back)
        except VehicleError:
            verified = False
        if mt == 1 and items and (_param("FENCE_ENABLE") or 0) >= 1:
            if not int(_param("FENCE_TYPE") or 0) & FENCE_POLYGONS:
                warnings.append(_("the vehicle does NOT watch these shapes: \"Polygons/circles\" is not switched on in the fence settings (FENCE_TYPE)"))
            elif warning := _watch_fence():
                warnings.append(warning)
        return {"ok": True, "result": n, "verified": verified, "warnings": warnings}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.get("/api/flight/fence")
def fence_download():
    r = _fly(FLIGHT.download_mission, 1)
    FLIGHT.fence = r["result"]["items"]
    return r


@app.post("/api/flight/fence")
def fence_upload(r: GeoReq):
    """Empty list = delete the geofence on the vehicle."""
    return _geo_upload(r, 1, safety.check_fence)


@app.get("/api/flight/rally")
def rally_download():
    return _fly(FLIGHT.download_mission, 2)


@app.post("/api/flight/rally")
def rally_upload(r: GeoReq):
    watched = None
    if VEHICLE.kind == "copter" and _fence_on():                 # ArduPlane uses them all
        shapes = FLIGHT.fence if int(_param("FENCE_TYPE") or 0) & FENCE_POLYGONS else []
        watched = (_alt_limit(), _fence_radius(), shapes)
    return _geo_upload(r, 2, lambda items, home: safety.check_rally(items, home, watched))


# ---------------------------------------------------------------- DataFlash logs
class LogDownloadReq(StrictModel):
    id: StrictInt = Field(ge=0, le=65535)


class LogEraseReq(StrictModel):
    confirm: StrictBool = False


@app.get("/api/vehicle/logs")
def logs_list():
    return _fly(LOGS.list)


@app.post("/api/vehicle/logs/download")
def logs_download(r: LogDownloadReq):
    try:
        return LOGS.start_download(r.id).as_dict()
    except VehicleError as e:
        _err(e, 409)


@app.get("/api/vehicle/logs/jobs")
def logs_jobs():
    """The running download: a page that was reloaded shows its progress again and can stop it."""
    return [j.as_dict() for j in LOGS.jobs.values() if j.state == "running"]


@app.get("/api/vehicle/logs/jobs/{job_id}")
def logs_job(job_id: str):
    j = LOGS.jobs.get(job_id)
    if not j:
        raise HTTPException(404, _("No such job"))
    return j.as_dict()


@app.post("/api/vehicle/logs/cancel")
def logs_cancel():
    LOGS.cancel()
    return {"ok": True}


@app.post("/api/vehicle/logs/erase")
def logs_erase(r: LogEraseReq):
    if not r.confirm:
        _safe(SafetyError(_("ALL logs on the vehicle will be permanently erased — this cannot be undone"), need_confirm=True))
    return _fly(LOGS.erase_all)


@app.get("/api/logs/files")
def log_files():
    return LOGS.files()


@app.get("/api/logs/files/{name}")
def log_file(name: str):
    try:
        p = LOGS.file_path(name)
    except VehicleError as e:
        raise HTTPException(404, str(e)) from None
    return FileResponse(p, media_type="application/octet-stream", filename=name)


@app.get("/api/logs/files/{name}/summary")
def log_file_summary(name: str):
    try:
        p = LOGS.file_path(name)
    except VehicleError as e:
        raise HTTPException(404, str(e)) from None
    try:
        return summarize_log(p)
    except Exception as e:      # noqa: BLE001 — a corrupt file gives a readable error, not a 500
        raise HTTPException(422, _("The log could not be read: {e}", e=e)) from None


class SigningReq(StrictModel):
    enable: StrictBool
    confirm: StrictBool = False
    source: Literal["random", "passphrase", "hex"] = "random"
    secret: str = Field("", max_length=200)
    label: str | None = Field(None, max_length=40)


@app.get("/api/vehicle/signing")
def signing_status():
    return VEHICLE.signing_status()


@app.post("/api/vehicle/signing")
def signing_set(r: SigningReq):
    """Turns MAVLink2 signing on (random key, passphrase or 64 hex digits) or off. When on, the vehicle only accepts commands
    signed with this key (except over USB); the key is stored on this computer in signing_keys.json
    in the settings folder of the user (Linux: ~/.config/gcs-configurator, Windows: AppData/Local/gcs-configurator)."""
    try:
        key = make_key(r.source, r.secret) if r.enable else None
    except VehicleError as e:
        _err(e, 422)
    if not r.confirm:
        _safe(SafetyError(_("The signing setting needs confirmation: if you lose the key you can only reach the "
                            "vehicle over USB"),
                          need_confirm=True))
    try:
        if r.enable:
            VEHICLE.enable_signing(key)
            if r.label is not None:
                VEHICLE.signing_label = clean_name(r.label, "") if r.label.strip() else ""
                set_label(VEHICLE.target_system, VEHICLE.signing_label)
        else:
            VEHICLE.disable_signing()
    except VehicleError as e:
        _err(e, 409)
    return VEHICLE.signing_status()


class ForgetReq(StrictModel):
    system: int = Field(ge=1, le=255)
    confirm: StrictBool = False


@app.get("/api/vehicle/signing/keys")
def signing_keys():
    """For which vehicles a key is stored on this computer (never the keys themselves)."""
    return VEHICLE.stored_keys()


@app.post("/api/vehicle/signing/forget")
def signing_forget(r: ForgetReq):
    """Deletes a stored key that does not fit the vehicle (any more). Nothing is sent."""
    if not r.confirm:
        _safe(SafetyError(_("The signing key stored for the vehicle ID {n} will be deleted from this computer. If the vehicle still uses it, "
                            "you can command it only over USB or after entering the key again", n=r.system), need_confirm=True))
    try:
        VEHICLE.forget_key(r.system)
    except VehicleError as e:
        _err(e, 409)
    return VEHICLE.stored_keys()


@app.post("/api/vehicle/signing/export")
def signing_export(r: ConfirmReq):
    """The key of the connected vehicle, to enter it on another computer. The only place that ever returns it."""
    key = load_signing_keys().get(str(VEHICLE.target_system)) if VEHICLE.conn else None
    if not key:
        _err(VehicleError(_("No key is stored for this vehicle")), 404)
    if not r.confirm:
        _safe(SafetyError(_("The secret key will be shown on the screen. Whoever knows it can command the vehicle"), need_confirm=True))
    return JSONResponse({"key": key}, headers={"Cache-Control": "no-store"})


# ----------------------------------------------------------------- settings of the Security screen
class SettingsReq(StrictModel):
    changes: dict[str, StrictBool | StrictInt]
    confirm: StrictBool = False


def _settings() -> dict:
    warnings = []
    if not SETTINGS.get("local_only"):
        warnings.append({"key": "local_only", "msg": _("Everybody on the network can reach the MAVLink port. Use signing on such a link")})
    return {"values": SETTINGS.all(), "warnings": warnings}


@app.get("/api/settings")
def settings_get():
    return _settings()


@app.post("/api/settings")
def settings_set(r: SettingsReq):
    ch = r.changes
    closing = ch == {"observers": False}          # sending the spectators away is always possible
    if not all(settings_valid(k, v) for k, v in ch.items()) or not ch:
        _err(ValueError(_("Unknown setting or value")), 422)
    if _armed() and not closing:
        _safe(SafetyError(_("The vehicle is ARMED: settings can only be changed on the ground")))
    if any(ch.get(k) is False and SETTINGS.get(k) for k in PROTECTIONS) and not r.confirm:
        _safe(SafetyError(_("This turns a protection off"), need_confirm=True))
    if ch.get("observers") and not SETTINGS.get("observers") and not r.confirm:
        _safe(SafetyError(_("People on the network who know the access code will be able to watch the flight (read only)"), need_confirm=True))
    if ch.get("observers") and DOOR.port_open is None:
        try:
            DOOR.open()
        except SafetyError as e:
            _safe(e)
    try:
        SETTINGS.update(ch)
    except OSError as e:
        if not SETTINGS.get("observers"):
            DOOR.close()
        _err(OSError(_("The settings could not be saved: {e}", e=e.strerror or e)), 500)
    if ch.get("observers") is False:
        DOOR.close()
    if "record_telemetry" in ch and VEHICLE.conn is not None and VEHICLE.recorder.status()["on"] != ch["record_telemetry"]:
        VEHICLE.recorder.start()                # also the connection that is already open; switched off, this closes the file
    if "adsb" in ch:
        TRAFFIC.clear()
        FLIGHT._streams_for = None          # ask the vehicle for traffic reports
    return _settings()


# ----------------------------------------------------------------- operator and observers
class GiveReq(StrictModel):
    to: str = Field(max_length=20)


class RemoveReq(StrictModel):
    id: str = Field(max_length=20)


def _who(request: Request) -> str | None:
    return client_id(request.headers.get("x-gcs-client"))


def _operator(request: Request) -> dict:
    return OPERATORS.status(_who(request), _armed(), request.headers.get("x-gcs-name"))


@app.get("/api/operator")
def operator_status(request: Request):
    return _operator(request)


@app.post("/api/operator/take")
def operator_take(r: ConfirmReq, request: Request):
    try:
        OPERATORS.take(_who(request), _armed(), r.confirm)
    except SafetyError as e:
        _safe(e)
    return _operator(request)


@app.post("/api/operator/release")
def operator_release(r: ConfirmReq, request: Request):
    try:
        OPERATORS.release(_who(request), _armed(), r.confirm)
    except SafetyError as e:
        _safe(e)
    return _operator(request)


@app.post("/api/operator/give")
def operator_give(r: GiveReq, request: Request):
    try:
        OPERATORS.give(_who(request), r.to)
    except SafetyError as e:
        _safe(e)
    return _operator(request)


@app.get("/api/observers")
def observers_list():
    return DOOR.info()


@app.post("/api/observers/remove")
def observers_remove(r: RemoveReq):
    if not DOOR.remove(r.id):
        _err(ValueError(_("This observer has already left")), 404)
    return DOOR.info()


# ----------------------------------------------------------------- telemetry playback
class ReplayOpenReq(StrictModel):
    name: str = Field(max_length=120)


class ReplayReq(StrictModel):
    action: Literal["play", "pause", "seek", "speed", "stop"]
    value: float | None = Field(None, allow_inf_nan=False)


def _replay(fn, *a):
    try:
        fn(*a)
    except TlogError as e:
        _err(e, e.code)
    return {"replay": REPLAY.status()}


@app.get("/api/replay/files")
def replay_files():
    return telemetry.files()


@app.post("/api/replay/open")
def replay_open(r: ReplayOpenReq):
    return _replay(REPLAY.open, r.name)


@app.post("/api/replay/control")
def replay_control(r: ReplayReq):
    if not REPLAY.active:
        _err(TlogError(_("No recording is open")), 409)
    if r.action in ("seek", "speed"):
        if r.value is None:
            _err(TlogError(_("A value is needed")), 422)
        return _replay(REPLAY.seek if r.action == "seek" else REPLAY.set_speed, r.value)
    return _replay({"play": REPLAY.play, "pause": REPLAY.pause, "stop": REPLAY.stop}[r.action])


@app.delete("/api/replay/files/{name}")
def replay_delete(name: str, confirm: bool = False):
    try:
        p = telemetry.file_path(name)
    except TlogError as e:
        _err(e, e.code)
    if name in (VEHICLE.recorder.name if VEHICLE.conn else None, REPLAY.name):
        _err(TlogError(_("This recording is in use")), 409)
    if not confirm:
        _safe(SafetyError(_("The recording {name} will be deleted permanently", name=name), need_confirm=True))
    try:
        platform_files.unlink(p)
    except PermissionError:                  # Windows: another program has the file open
        _err(TlogError(_("This recording is in use")), 409)
    return telemetry.files()


@app.get("/api/vehicle/jobs")
def vehicle_jobs():
    """Running/finished jobs stay on the server even if the page is reloaded."""
    return [j.as_dict() for j in VEHICLE.jobs.values()]


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
