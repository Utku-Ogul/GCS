"""GCS Parça Yapılandırıcı — web API + arayüz.

Çalıştırma:  scripts/configurator.sh   (veya: uvicorn app.main:app --port 8080)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import math

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from . import catalog, paramfile, rules, safety, versions
from .safety import PRESENCE, SafetyError
from .vehicle import SOURCE_SYSTEM
from .flight import FLIGHT, MISSION_COMMANDS
from .logs import LOGS, summarize as summarize_log
from .version import VERSION, version_info
from .vehicle import VEHICLE, VehicleError

ROOT = Path(__file__).resolve().parent.parent
BUILDS_DIR = ROOT / "builds"
WEB_DIR = ROOT / "web"

app = FastAPI(title="GCS Parça Yapılandırıcı", version=VERSION)

# Sunucunun durum sorgusu sayılan uçları: tarayıcı bunları sorguladıkça "operatör var" kabul edilir
PRESENCE_PATHS = ("/api/flight", "/api/vehicle")


@app.middleware("http")
async def guard(request: Request, call_next):
    """DNS rebinding / CSRF / ağ erişimi koruması + güvenlik başlıkları + operatör varlığı."""
    client = request.client.host if request.client else None
    deny = safety.check_request(request.method, request.url.path, {k.lower(): v for k, v in request.headers.items()}, client)
    if deny:
        return JSONResponse({"detail": deny[1]}, status_code=deny[0])
    # Gövde boyut sınırı (DoS): en büyük meşru istek 700 öğelik görev / parça listesi, 2 MB'ın çok altında
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            size = int(request.headers.get("content-length", "0"))
        except ValueError:
            size = -1
        if size < 0 or size > safety.MAX_BODY_BYTES:
            return JSONResponse({"detail": f"İstek gövdesi çok büyük (sınır {safety.MAX_BODY_BYTES // 1024} KiB)"},
                                status_code=413)
        if "content-length" not in request.headers and request.headers.get("transfer-encoding"):
            return JSONResponse({"detail": "Parçalı (chunked) istek gövdesi kabul edilmez"}, status_code=411)
    # ?observer=1: izleme araçları/testler durumu okur ama "operatör ekranı" sayılmaz (heartbeat'i canlı tutmaz)
    # Yalnız uygulamanın kendi istekleri (X-GCS-Request) operatör sayılır: başka sitedeki <img>/no-cors GET'i
    # heartbeat'i canlı tutamaz (RT-03).
    if (request.method == "GET" and request.url.path in PRESENCE_PATHS and request.query_params.get("observer") != "1"
            and request.headers.get(safety.CSRF_HEADER) == "1"):
        PRESENCE.seen()
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = safety.CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith("/api/"):
        # arayüz dosyaları: güncellemeden sonra tarayıcı eski JS/CSS ile (yarım yeni sürüm) çalışmasın
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _safe(e: SafetyError):
    raise HTTPException(status_code=e.code, detail={"msg": str(e), "need_confirm": e.need_confirm})


def _view(request: Request, target_mode: str | None = None):
    safety.check_view(request.headers.get("x-gcs-seen-mode"), request.headers.get("x-gcs-seen-age-ms"),
                      FLIGHT.mode, target_mode)


def _param(name: str) -> float | None:
    return VEHICLE.params.get(name)


def _alt_limit() -> float | None:
    if (_param("FENCE_ENABLE") or 0) >= 1 and int(_param("FENCE_TYPE") or 0) & 1:
        return _param("FENCE_ALT_MAX")
    return None


def _params_complete() -> bool:
    return VEHICLE.param_count > 0 and not VEHICLE.params_loading and len(VEHICLE.params) >= VEHICLE.param_count



class StrictModel(BaseModel):
    """İstek gövdeleri katı doğrulanır: true/false sayı yerine, "1" bool yerine geçmez (güvenlik bayrakları)."""
    model_config = ConfigDict(strict=True)

class Build(StrictModel):
    """Bir dronun parça listesi + özellikleri."""
    firmware: str | None = Field(None, pattern=r"^\d{1,2}\.\d{1,2}(\.\d{1,3})?$")   # None -> bağlı araçtan / varsayılan
    name: str = Field("", max_length=80)
    components: dict[str, list[dict] | dict | None] = Field(default_factory=dict)   # kategori -> örnek listesi
    options: dict = Field(default_factory=dict)


BAUDS = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 111100, 115200, 230400, 256000, 460800, 500000, 921600, 1500000, 2000000)


class ConnectReq(StrictModel):
    url: str = Field("udpin:0.0.0.0:14551", min_length=1, max_length=200)
    baud: StrictInt = 115200

    @field_validator("baud")
    @classmethod
    def _baud(cls, v):
        if v not in BAUDS:
            raise ValueError(f"desteklenmeyen baud: {v}")
        return v


PARAM_NAME = r"^[A-Za-z][A-Za-z0-9_]{0,15}$"     # ArduPilot parametre adı: en çok 16 karakter


class WriteItem(StrictModel):
    name: str = Field(pattern=PARAM_NAME)
    value: float
    bits: StrictInt | None = None


class WriteReq(StrictModel):
    params: list[WriteItem]


def _err(e: Exception, code: int = 400):
    raise HTTPException(status_code=code, detail=str(e))


# ----------------------------------------------------------------- katalog
@app.get("/api/catalog")
def get_catalog():
    cat = catalog.load_catalog()
    return {**cat, "versions": versions.available_versions(), "default_version": versions.DEFAULT_VERSION}


@app.get("/api/param-names/{version}")
def param_names(version: str):
    """Özel parametre alanında otomatik tamamlama için: [[ad, başlık], ...]"""
    try:
        meta = versions.metadata(versions.closest_version(version))
    except ValueError as e:
        _err(e, 422)
    return [[k, v.get("h", "")] for k, v in sorted(meta.items())]


# ----------------------------------------------------------------- üretim
@app.post("/api/generate")
def generate(build: Build):
    fw = build.firmware or (VEHICLE.fw_version if VEHICLE.connected else None)
    result = rules.generate(build.components, build.options, fw)

    have_vehicle = VEHICLE.connected and bool(VEHICLE.params)
    for p in result["params"]:
        cur = VEHICLE.params.get(p["name"]) if have_vehicle else None
        if p["bits"] is not None and cur is not None:
            p["value"] = float(int(cur) | p["bits"])
        p["current"] = cur
        if not have_vehicle:
            p["status"] = "offline"
        elif cur is None:
            p["status"] = "missing"
        else:
            from .vehicle import same_value
            p["status"] = "same" if same_value(cur, p["value"]) else "changed"
    result["vehicle"] = have_vehicle
    return result


@app.post("/api/export", response_class=PlainTextResponse)
def export(build: Build):
    result = generate(build)
    if result["errors"]:
        _err(ValueError("; ".join(result["errors"])))
    header = (f"GCS Parça Yapılandırıcı — {build.name or 'adsız yapı'}\n"
              f"Hedef: ArduCopter {result['version']}\n"
              "Mission Planner / MAVProxy / QGC 'Load from file' ile yüklenebilir")
    text = paramfile.dumps({p["name"]: p["value"] for p in result["params"]}, header)
    fname = re.sub(r"[^\w.-]+", "_", build.name or "gcs") + ".param"
    return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ----------------------------------------------------------------- kayıtlı yapılar
def _build_path(name: str) -> Path:
    safe = re.sub(r"[^\w.-]+", "_", name).strip("_")
    if not safe:
        _err(ValueError("Geçersiz yapı adı"))
    return BUILDS_DIR / f"{safe}.json"


@app.get("/api/builds")
def list_builds():
    BUILDS_DIR.mkdir(exist_ok=True)
    return sorted(json.loads(p.read_text(encoding="utf-8")).get("name", p.stem) for p in BUILDS_DIR.glob("*.json"))


@app.get("/api/builds/{name}")
def get_build(name: str):
    path = _build_path(name)
    if not path.exists():
        _err(FileNotFoundError(name), 404)
    return json.loads(path.read_text(encoding="utf-8"))


@app.put("/api/builds/{name}")
def save_build(name: str, build: Build):
    BUILDS_DIR.mkdir(exist_ok=True)
    build.name = name
    p = _build_path(name)
    p.write_text(build.model_dump_json(indent=2), encoding="utf-8")
    p.chmod(0o600)                       # yapı dosyası yalnız sahibine açık (çok kullanıcılı PC)
    return {"ok": True}


@app.delete("/api/builds/{name}")
def delete_build(name: str):
    _build_path(name).unlink(missing_ok=True)
    return {"ok": True}


# ----------------------------------------------------------------- araç
@app.get("/api/vehicle")
def vehicle_status():
    return VEHICLE.status()


@app.post("/api/vehicle/connect")
def vehicle_connect(req: ConnectReq):
    try:
        FLIGHT.reset()
        VEHICLE.connect(req.url, req.baud)
        FLIGHT.ensure_streams()
        VEHICLE.fetch_params()
    except (VehicleError, OSError) as e:
        _err(e)
    return VEHICLE.status()


@app.get("/api/version")
def api_version():
    """Application version (VERSION file) and git build info."""
    return version_info()


@app.get("/api/vehicle/ports")
def vehicle_ports():
    """Seri portlar (USB otopilot, SiK/RFD telemetri radyosu). Mission Planner'daki port listesi gibi."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        if (p.hwid or "n/a") == "n/a" and not p.vid:      # anakarttaki boş /dev/ttyS* gibi gerçek olmayan portlar
            continue
        desc = " ".join(x for x in (p.description, p.manufacturer) if x and x != "n/a")
        out.append({"device": p.device, "description": desc or p.device,
                    "hint": "otopilot" if any(k in (desc or "").lower() for k in ("ardupilot", "cube", "pixhawk", "px4", "fmu", "matek", "kakute", "speedybee"))
                    else "telemetri" if any(k in (desc or "").lower() for k in ("ftdi", "cp210", "sik", "rfd", "ch340", "pl2303")) else ""})
    return sorted(out, key=lambda x: (x["hint"] == "", x["device"]))


@app.post("/api/vehicle/disconnect")
def vehicle_disconnect():
    VEHICLE.disconnect()
    VEHICLE.reset_state()
    return VEHICLE.status()


@app.post("/api/vehicle/refresh")
def vehicle_refresh():
    try:
        VEHICLE.fetch_params()
    except VehicleError as e:
        _err(e)
    return VEHICLE.status()


@app.post("/api/vehicle/write")
def vehicle_write(req: WriteReq):
    try:
        if VEHICLE.params_loading:
            raise VehicleError("Parametreler yükleniyor — tam liste gelmeden toplu yazma yapılmaz")
        if not all(math.isfinite(p.value) for p in req.params):
            raise VehicleError("Değerlerden biri sayı değil (NaN/Inf)")
        job = VEHICLE.start_write([p.model_dump() for p in req.params])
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
    try:
        VEHICLE.reboot()
    except VehicleError as e:
        _err(e)
    return {"ok": True}


@app.get("/api/vehicle/backups/{name}")
def vehicle_backup(name: str):
    path = (ROOT / "backups" / Path(name).name)
    if not path.exists():
        _err(FileNotFoundError(name), 404)
    return FileResponse(path, filename=path.name)


# ----------------------------------------------------------------- web arayüzü
# ----------------------------------------------------------------- uçuş ekranı
class ModeReq(StrictModel):
    mode: str


class ArmReq(StrictModel):
    arm: StrictBool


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


@app.get("/api/flight")
def flight_state():
    st = FLIGHT.state()
    st["link_age_s"] = VEHICLE.link_age()
    st["operator_present"] = PRESENCE.active()
    st["heartbeat_suspended"] = VEHICLE.conn is not None and not PRESENCE.active()
    st["other_gcs"] = VEHICLE.other_gcs_ids()
    st["params_complete"] = _params_complete()
    st["signing"] = VEHICLE.signing_status() if VEHICLE.conn else None
    fs = VEHICLE.params.get("FS_GCS_ENABLE")
    sid = VEHICLE.params.get("MAV_GCS_SYSID", VEHICLE.params.get("SYSID_MYGCS"))
    st["gcs_failsafe"] = None if fs is None else {
        "enabled": int(fs) != 0, "watched_sysid": None if sid is None else int(sid), "our_sysid": SOURCE_SYSTEM,
        "watches_us": sid is not None and int(sid) == SOURCE_SYSTEM}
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
    """Genel MAVLink COMMAND_LONG (servo, röle, kalibrasyon, gimbal, hız, ev konumu...)."""
    try:
        fn = (VEHICLE.params.get(f"SERVO{int(r.params[0])}_FUNCTION")
              if r.command == 183 and r.params and math.isfinite(r.params[0]) else None)
        safety.check_command(r.command, r.params[:7], VEHICLE.armed, fn)
        if r.command not in (246, 241, 42424, 42425, 42426, 42429):   # bakım komutları zaten ARM'da yasak
            _view(request)
        if VEHICLE.params_loading:
            raise SafetyError("Parametreler yükleniyor — komutlar tam liste gelince açılır")
        if r.command == safety.CMD_SET_HOME and (r.params[:1] or [0])[0] == 0 and len(r.params) >= 6:
            t = FLIGHT.t
            safety.check_far("home", (t["lat"], t["lon"]) if t.get("lat") is not None else None,
                             (r.params[4], r.params[5]), r.confirm)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.command, r.command, *r.params[:7])


@app.get("/api/vehicle/params")
def vehicle_params():
    v = versions.closest_version(VEHICLE.fw_version) if VEHICLE.fw_version else versions.DEFAULT_VERSION
    meta = versions.metadata(v)
    return [{"name": k, "value": val, **{x: meta.get(k, {}).get(x) for x in ("h", "u", "r", "v")}}
            for k, val in sorted(VEHICLE.params.items())]


@app.post("/api/vehicle/param")
def vehicle_param(r: ParamReq):
    try:
        if not VEHICLE.connected:
            raise VehicleError("Araç bağlı değil")
        name = r.name.upper()
        if name not in VEHICLE.params:
            raise SafetyError(f"{name}: araçta böyle bir parametre yok", 404)
        v = versions.closest_version(VEHICLE.fw_version) if VEHICLE.fw_version else versions.DEFAULT_VERSION
        safety.check_param_write(name, r.value, VEHICLE.armed, versions.metadata(v).get(name), r.confirm, _params_complete())
        return {"name": name, "value": VEHICLE.set_param(name, r.value)}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.get("/api/flight/commands")
def flight_commands():
    return {str(k): {"name": n, "params": p, "pos": pos} for k, (n, p, pos) in MISSION_COMMANDS.items()}


class SeqReq(StrictModel):
    seq: int


@app.post("/api/flight/mission/current")
def mission_current(r: SeqReq, request: Request):
    try:
        _view(request)
        total = (FLIGHT.raw.get("MISSION_CURRENT") or {}).get("total")
        if r.seq < 1 or (total and r.seq >= total):
            raise SafetyError(f"WP {r.seq} görevde yok (1..{(total or 1) - 1})", 422)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.set_current, r.seq)


@app.post("/api/flight/mode")
def flight_mode(r: ModeReq, request: Request):
    try:
        _view(request, r.mode)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.set_mode, r.mode)


@app.post("/api/flight/arm")
def flight_arm(r: ArmReq, request: Request):
    try:
        if r.arm:
            _view(request)
            if VEHICLE.params_loading:
                raise SafetyError("Parametreler yükleniyor — tamamlanmadan ARM edilemez")
    except SafetyError as e:
        _safe(e)
    # DISARM düz gönderilir: araç uçuştaysa ArduPilot reddeder; asla otomatik zorlamaya yükseltilmez
    return _fly(FLIGHT.arm, r.arm)


EMERGENCY_PHRASE = "MOTORLARI DURDUR"


@app.post("/api/flight/emergency-stop")
def flight_emergency_stop(r: EmergencyReq):
    """Zorlamalı disarm (21196): motorlar havada durur, araç düşer. Yalnız ifade aynen yazılırsa."""
    if r.confirm != EMERGENCY_PHRASE:
        _safe(SafetyError(f"Acil durdurma için onay ifadesi gerekli: '{EMERGENCY_PHRASE}'", 422))
    return _fly(FLIGHT.command, safety.CMD_ARM, 0, safety.FORCE_DISARM_MAGIC)


@app.post("/api/flight/takeoff")
def flight_takeoff(r: AltReq, request: Request):
    try:
        _view(request)
        safety.check_takeoff_alt(r.alt, _alt_limit(), r.confirm)
        if VEHICLE.params_loading:
            raise SafetyError("Parametreler yükleniyor — kalkış bekletildi")
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.takeoff, r.alt)


@app.post("/api/flight/goto")
def flight_goto(r: GotoReq, request: Request):
    try:
        _view(request)
        t = FLIGHT.t
        safety.check_far("goto", (t["lat"], t["lon"]) if t.get("lat") is not None else None, (r.lat, r.lon), r.confirm)
        if not math.isfinite(r.alt) or r.alt < 1:
            raise SafetyError("Hedef irtifa en az 1 m olmalı", 422)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.goto, r.lat, r.lon, r.alt)


@app.post("/api/flight/mission/start")
def flight_mission_start(request: Request):
    try:
        _view(request)
    except SafetyError as e:
        _safe(e)
    return _fly(FLIGHT.start_mission)


@app.get("/api/flight/mission")
def mission_download():
    return _fly(FLIGHT.download_mission)


def _items_equal(a: list[dict], b: list[dict]) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if int(x.get("command", 16)) != int(y.get("command", 16)):
            return False
        for k, tol in (("lat", 1e-6), ("lon", 1e-6), ("alt", 0.05)):
            if abs(float(x.get(k, 0) or 0) - float(y.get(k, 0) or 0)) > tol:
                return False
    return True


@app.post("/api/flight/mission")
def mission_upload(r: MissionReq):
    try:
        if not VEHICLE.connected:
            raise VehicleError("Araç bağlı değil")
        nopos = {k for k, (_, _, pos) in MISSION_COMMANDS.items() if not pos}
        terrain_ok = (_param("TERRAIN_ENABLE") or 0) >= 1 or (_param("RNGFND1_TYPE") or 0) >= 1 \
            or "TERRAIN_ENABLE" not in VEHICLE.params
        warnings = safety.check_mission(r.items, FLIGHT.home, r.confirm, _alt_limit(), nopos or None, terrain_ok)
        if VEHICLE.armed and FLIGHT.mode == "AUTO" and not r.confirm:
            raise SafetyError("Araç AUTO görevde uçuyor: görevi uçuşta değiştirmek için onaylayın", need_confirm=True)
        n = FLIGHT.upload_mission(r.items)
        try:   # yükleme sonrası araçtan geri oku ve karşılaştır
            back = FLIGHT.download_mission()["items"]
            verified = _items_equal(r.items, back)
        except VehicleError:
            verified = False
        return {"ok": True, "result": n, "verified": verified, "warnings": warnings}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.delete("/api/flight/mission")
def mission_clear(confirm: bool = False):
    if VEHICLE.armed and FLIGHT.mode == "AUTO" and not confirm:
        _safe(SafetyError("Araç AUTO görevde uçuyor: görevi silmek için onaylayın", need_confirm=True))
    return _fly(FLIGHT.clear_mission)


# ---------------------------------------------------------------- geofence / rally (MAVLink görev türleri 1 ve 2)
class GeoItem(StrictModel):
    command: StrictInt
    lat: float
    lon: float
    p1: float = 0
    alt: float = 0


class GeoReq(StrictModel):
    items: list[GeoItem] = Field(max_length=500)
    confirm: StrictBool = False


def _geo_equal(a: list[dict], b: list[dict]) -> bool:
    return len(a) == len(b) and all(
        int(x["command"]) == int(y["command"]) and abs(x["lat"] - y["lat"]) < 1e-6 and abs(x["lon"] - y["lon"]) < 1e-6
        and abs(float(x.get("p1", 0)) - float(y.get("p1", 0))) < 0.05 for x, y in zip(a, b))


def _geo_upload(r: GeoReq, mt: int, check):
    try:
        if not VEHICLE.connected:
            raise VehicleError("Araç bağlı değil")
        items = [i.model_dump() for i in r.items]
        warnings = check(items, FLIGHT.home)
        if VEHICLE.armed and not r.confirm:
            raise SafetyError(("Geofence" if mt == 1 else "Rally noktaları") + " uçuşta değiştiriliyor — onaylayın",
                              need_confirm=True)
        if warnings and not r.confirm:
            raise SafetyError("; ".join(warnings), need_confirm=True)
        if not items:
            FLIGHT.clear_mission(mt)
            n = 0
        else:
            n = FLIGHT.upload_mission(items, mt)
        try:
            back = FLIGHT.download_mission(mt)["items"] if items else []
            verified = _geo_equal(items, back)
        except VehicleError:
            verified = False
        return {"ok": True, "result": n, "verified": verified, "warnings": warnings}
    except SafetyError as e:
        _safe(e)
    except VehicleError as e:
        _err(e, 409)


@app.get("/api/flight/fence")
def fence_download():
    return _fly(FLIGHT.download_mission, 1)


@app.post("/api/flight/fence")
def fence_upload(r: GeoReq):
    """Boş liste = araçtaki geofence'i sil."""
    return _geo_upload(r, 1, safety.check_fence)


@app.get("/api/flight/rally")
def rally_download():
    return _fly(FLIGHT.download_mission, 2)


@app.post("/api/flight/rally")
def rally_upload(r: GeoReq):
    return _geo_upload(r, 2, safety.check_rally)


# ---------------------------------------------------------------- DataFlash kayıtları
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


@app.get("/api/vehicle/logs/jobs/{job_id}")
def logs_job(job_id: str):
    j = LOGS.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "İş yok")
    return j.as_dict()


@app.post("/api/vehicle/logs/cancel")
def logs_cancel():
    LOGS.cancel()
    return {"ok": True}


@app.post("/api/vehicle/logs/erase")
def logs_erase(r: LogEraseReq):
    if not r.confirm:
        _safe(SafetyError("Araçtaki TÜM kayıtlar kalıcı olarak silinecek — geri alınamaz", need_confirm=True))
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
    except Exception as e:      # noqa: BLE001 — bozuk dosya 500 değil, okunur hata
        raise HTTPException(422, f"Kayıt okunamadı: {e}") from None


class SigningReq(StrictModel):
    enable: StrictBool
    confirm: StrictBool = False


@app.get("/api/vehicle/signing")
def signing_status():
    return VEHICLE.signing_status()


@app.post("/api/vehicle/signing")
def signing_set(r: SigningReq):
    """MAVLink2 imzalamayı aç/kapat. Açınca araç yalnız bu anahtarla imzalı komutları kabul eder (USB hariç);
    anahtar bu bilgisayarda ~/.config/gcs-configurator/signing_keys.json içinde saklanır."""
    if not r.confirm:
        _safe(SafetyError("İmzalama ayarı onay ister: anahtarı kaybederseniz araca yalnız USB ile erişebilirsiniz",
                          need_confirm=True))
    try:
        (VEHICLE.enable_signing if r.enable else VEHICLE.disable_signing)()
    except VehicleError as e:
        _err(e, 409)
    return VEHICLE.signing_status()


@app.get("/api/vehicle/jobs")
def vehicle_jobs():
    """Sayfa yenilense bile süren/biten işler sunucuda kalır."""
    return [j.as_dict() for j in VEHICLE.jobs.values()]


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
