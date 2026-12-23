"""ArduPilot simulator (SITL) started from the connection bar, on Linux and Windows.

SITL is the real flight code compiled for a computer, so everything after the connection (parameter upload, reboot, missions,
failsafes, logs) takes the same path as with a real vehicle. This module only
  * finds or downloads the program from firmware.ardupilot.org,
  * describes the airframe of the current build to it (weight, propellers, battery, motor positions, GPS port),
  * replaces what cannot exist in a simulation (analog pins, CAN, distance sensors) and says so: see adapt().
The link is UDP on 127.0.0.1, so the UDP protection is in use as well. The simulated vehicle has its own system ID: a signing key or
settings of a real vehicle are never mixed up with it.
"""
from __future__ import annotations

import atexit
import hashlib
import http.client
import json
import math
import os
import platform
import re
import socket
import subprocess
import threading
import urllib.request
from pathlib import Path

from . import catalog, partspec, platform_files, quadplane, rules
from .i18n import N_, _, start_thread

HOST = "https://firmware.ardupilot.org/"
WINDOWS = os.name == "nt"
SYSID = 201
HOME = (39.925018, 32.836956, 938.0)
MAX_FILE = 64 << 20
REPO = Path(__file__).resolve().parent.parent.parent
DLLS = ("cygatomic-1.dll", "cyggcc_s-1.dll", "cyggcc_s-seh-1.dll", "cyggomp-1.dll", "cygiconv-2.dll", "cygintl-8.dll", "cygquadmath-0.dll",
        "cygssp-0.dll", "cygstdc++-6.dll", "cygwin1.dll")
LOCK = threading.RLock()


class SimError(Exception):
    pass


def data_dir() -> Path:
    """In the folder of the user also when started from source: programs do not belong in the repository."""
    return platform_files.data_dir(packaged=True) / "simulator"


# ================================================================= the program
def program_name(vehicle: str, windows: bool | None = None) -> str:
    if WINDOWS if windows is None else windows:
        return {"copter": "ArduCopter.exe", "plane": "ArduPlane.exe"}[vehicle]
    return {"copter": "arducopter", "plane": "arduplane"}[vehicle]


def downloads(vehicle: str, windows: bool | None = None, machine: str | None = None) -> list[tuple[str, str]]:
    """[(address, file name)] of the stable release. Raises SimError if ArduPilot publishes nothing for this computer."""
    machine = (machine or platform.machine()).lower()
    name = {"copter": "Copter", "plane": "Plane"}[vehicle]
    if WINDOWS if windows is None else windows:
        base = f"{HOST}Tools/MissionPlanner/sitl/{name}Stable/"
        return [(f"{base}Ardu{name}.elf", f"Ardu{name}.exe")] + [(base + d, d) for d in DLLS]
    arch = {"x86_64": "SITL_x86_64_linux_gnu", "amd64": "SITL_x86_64_linux_gnu", "armv7l": "SITL_arm_linux_gnueabihf"}.get(machine)
    if platform.system() == "Darwin" or not arch:
        raise SimError(_("ArduPilot publishes no ready-made simulator for this computer ({machine}); build it with scripts/setup_ardupilot.sh",
                         machine=machine))
    return [(f"{HOST}{name}/stable/{arch}/ardu{name.lower()}", f"ardu{name.lower()}")]


def find_program(vehicle: str) -> Path | None:
    """GCS_SITL_DIR, then a simulator built from source in this repository, then the downloaded one."""
    name = program_name(vehicle)
    places = [Path(os.environ["GCS_SITL_DIR"])] if os.environ.get("GCS_SITL_DIR") else []
    if not WINDOWS:
        places.append(REPO / "external" / "ardupilot" / "build" / "sitl" / "bin")
    for d in places:
        if (d / name).is_file():
            return d / name
    d = data_dir() / "bin" / vehicle
    return d / name if (d / name).is_file() and _intact(d) else None


def _intact(folder: Path) -> bool:
    """The files are still the ones that were downloaded."""
    try:
        sums = json.loads((folder / "sha256.json").read_text(encoding="utf-8"))
        return bool(sums) and all(hashlib.sha256((folder / n).read_bytes()).hexdigest() == h for n, h in sums.items())
    except (OSError, ValueError, AttributeError):
        return False


def _looks_right(name: str, head: bytes) -> bool:
    return head.startswith(b"MZ" if name.endswith((".exe", ".dll")) else b"\x7fELF")


class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(HOST):
            raise SimError(_("The download was redirected to another address and was stopped"))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(vehicle: str, progress=lambda done, total: None, opener=None) -> Path:
    """Fetches the simulator over HTTPS. Nothing is left behind or used unless every file arrived."""
    opener = opener or urllib.request.build_opener(_SameHost)
    folder = data_dir() / "bin" / vehicle
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sha256.json").unlink(missing_ok=True)
    files, sums = downloads(vehicle), {}
    for i, (url, name) in enumerate(files):
        part = folder / (name + ".part")
        digest, size = hashlib.sha256(), 0
        try:
            with opener.open(urllib.request.Request(url, headers={"User-Agent": "gcs-simulator"}), timeout=30) as r, open(part, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                while chunk := r.read(1 << 16):
                    if not size and not _looks_right(name, chunk):
                        raise SimError(_("{name}: the downloaded file is not a program", name=name))
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise SimError(_("{name}: the download is larger than expected", name=name))
                    digest.update(chunk)
                    f.write(chunk)
                    progress((i + size / max(total, size)) / len(files), 1)
            if not size or (total and size != total):
                raise SimError(_("{name}: the download is incomplete", name=name))
        except (OSError, ValueError, http.client.HTTPException) as e:     # also a broken transfer or a nonsense length
            part.unlink(missing_ok=True)
            raise SimError(_("The simulator could not be downloaded: {e}", e=e)) from None
        except SimError:
            part.unlink(missing_ok=True)
            raise
        os.replace(part, folder / name)
        sums[name] = digest.hexdigest()
    if not WINDOWS:
        platform_files.make_executable(folder / program_name(vehicle))
    platform_files.write_private(folder / "sha256.json", json.dumps(sums))
    return folder / program_name(vehicle)


# ================================================================= the airframe
CW, CCW = -1, 1
X4 = [(45, CCW), (-135, CCW), (-45, CW), (135, CW)]
OCTA_X = [(22.5, CW), (-157.5, CW), (67.5, CCW), (157.5, CCW), (-22.5, CCW), (-112.5, CCW), (-67.5, CW), (112.5, CW)]
# The model of SITL turns motors 3, 4, 7 and 8 the other way round than ArduCopter expects for this layout: no yaw control.
X8_CW = [(45, CCW), (45, CW), (135, CW), (135, CCW), (-135, CCW), (-135, CW), (-45, CW), (-45, CCW)]
Y6B = [(60, CW), (60, CCW), (180, CW), (180, CCW), (-60, CW), (-60, CCW)]               # AP_MotorsMatrix::setup_y6_matrix; SITL only has the default
Y6F = [(180, CCW), (60, CCW), (-60, CCW), (180, CW), (60, CW), (-60, CW)]
# (FRAME_CLASS, FRAME_TYPE) -> model of SITL, motor positions if the model has other ones
COPTER = {
    (1, 0): ("+", None), (1, 1): ("x", None), (1, 3): ("x", [(a, -y) for a, y in X4]), (1, 12): ("bfx", None), (1, 18): ("bfxrev", None),
    (1, 13): ("djix", None), (1, 14): ("cwx", None), (2, 0): ("hexa", None), (2, 1): ("hexax", None), (2, 13): ("hexa-dji", None),
    (2, 14): ("hexa-cwx", None), (3, 0): ("octa", None), (3, 1): ("octa", OCTA_X), (3, 13): ("octa-dji", None), (3, 14): ("octa-cwx", None),
    (4, 1): ("octa-quad", None), (4, 14): ("octa-quad-cwx", X8_CW), (12, 1): ("dodeca-hexa", None), (14, 14): ("deca-cwx", None), (14, 0): ("deca", None),
}
BY_COUNT = {4: "x", 6: "hexax", 8: "octa", 10: "deca", 12: "dodeca-hexa"}
VTOL = {"quad_x": ("quadplane", None), "quad_plus": ("quadplane-plus", None), "hexa_x": ("quadplane-hexax", None), "octa_x": ("quadplane-octa", OCTA_X),
        "tri": ("quadplane-tri", None)}
SURFACES = {1: 4, 2: 19, 3: 70, 4: 21}


class Plan:
    """What the simulator is started with."""

    def __init__(self):
        self.vehicle = "copter"
        self.model = "x"
        self.physics: dict = {}
        self.defaults: dict[str, float] = {}
        self.gps = {3: 1}                    # SERIALn -> receiver
        self.keep_outputs = False            # the build uses other outputs than the simulated airframe
        self.has_frame = False
        self.notes: list[str] = []


def _air_density() -> float:
    return 1.225


def physics(auw_g, prop_in, motors: int, cells, capacity_mah, chemistry, expo, motor_max_a=None, size_mm=None, pwm=None) -> dict:
    """Airframe file of SITL (SIM_Frame.cpp) from the parts. Hover power: momentum theory with a figure of merit of 0.6."""
    mass, area = auw_g / 1000, motors * math.pi * (prop_in * 0.0254 / 2) ** 2
    vmax, vmin = rules.CHEMISTRY[chemistry]
    full, nominal = vmax * cells, (vmax + vmin) / 2 * cells
    weight, merit = mass * 9.81, 0.6
    power = weight ** 1.5 / math.sqrt(2 * _air_density() * area) / merit
    hover = 0.35
    if motor_max_a:                           # thrust with full throttle from the electrical power of the motors
        most = (motors * motor_max_a * nominal * merit * math.sqrt(2 * _air_density() * area)) ** (2 / 3)
        share = min(1.0, weight / most)       # solve (1-e)·x + e·x² = share for the throttle x
        hover = share if expo <= 0 else (-(1 - expo) + math.sqrt((1 - expo) ** 2 + 4 * expo * share)) / (2 * expo)
    return {
        "mass": round(mass, 3), "diagonal_size": round((size_mm or prop_in * 25.4 * 2) / 1000, 3), "disc_area": round(area, 4),
        "refVoltage": round(nominal, 2), "refCurrent": round(power / nominal, 2), "refAlt": 0, "maxVoltage": round(full, 2),
        "battCapacityAh": round(capacity_mah / 1000, 3), "refBatRes": round(0.003 * cells * 5000 / capacity_mah, 4), "propExpo": round(expo, 2),
        "hoverThrOut": round(min(0.8, max(0.1, hover)), 3), "pwmMin": (pwm or (1000, 2000))[0], "pwmMax": (pwm or (1000, 2000))[1], "num_motors": motors,
    }


def _positions(plan: Plan, layout, dist=None) -> None:
    size = plan.physics.setdefault("diagonal_size", 0.35)
    far = max(dist) if dist else 1
    for i, (angle, yaw) in enumerate(layout, 1):
        r = size * (dist[i - 1] / far if dist else 1)
        a = math.radians(angle)
        plan.physics[f"motor{i}_position"] = [round(math.cos(a) * r, 4) + 0.0, round(math.sin(a) * r, 4) + 0.0, 0]
        plan.physics[f"motor{i}_yaw"] = yaw


def make_plan(components: dict | None, options: dict | None = None, firmware: str | None = None) -> tuple[Plan, dict | None]:
    """The simulated airframe for a build. Returns the plan and the generated parameters (None: without a usable build)."""
    plan = Plan()
    if components:                         # the same calculated values as in the rule engine
        components = partspec.apply(components)[0]
    result = rules.generate(components, options, firmware) if components else None
    if result and result["errors"]:
        plan.notes.append(_("The build still has errors, so a standard quadcopter is simulated"))
        plan.notes += dict.fromkeys(result["errors"])      # which ones, each once
        result = None
    if not result:
        plan.defaults.update(FRAME_CLASS=1, FRAME_TYPE=1, BATT_MONITOR=4)
        return plan, None
    got = {p["name"]: p["value"] for p in result["params"]}
    part = {c: (catalog.instances(components.get(c)) or [{}])[0] for c in ("frame", "vtol_frame", "motor", "propeller", "battery", "optical_flow")}
    plan.vehicle = result["vehicle"]
    pre = "Q_M_" if plan.vehicle == "plane" else "MOT_"
    layout = dist = None
    if plan.vehicle == "plane":
        layout, motors, air = _vtol(plan, part["vtol_frame"], got)
        plan.defaults.update({k: got[k] for k in ("Q_ENABLE", "Q_FRAME_CLASS", "Q_FRAME_TYPE") if k in got})
        size, auw = None, air.get("auw_g")
        if auw:
            auw = float(auw) / 1.5             # SITL adds half of the weight of the lift frame for wing and fuselage
        plan.notes.append(_("Wing and fuselage are the general model of ArduPilot: stall speed and glide are not those of your aircraft"))
    else:
        air = part["frame"]
        cls, typ = int(float(air.get("frame_class") or 1)), int(float(1 if air.get("frame_type") is None else air["frame_type"]))
        motors = len(air.get("motors") or []) if cls == 15 else rules.MOTOR_COUNT.get(cls, 4)
        if cls == 15:
            if motors not in BY_COUNT:
                raise SimError(_("A custom frame with {n} motors cannot be simulated", n=motors))
            plan.model = BY_COUNT[motors]
            layout = [(float(m["angle"]), CW if m["dir"] == "cw" else CCW) for m in air["motors"]]
            dist = [float(m.get("dist") or 1) for m in air["motors"]]
        elif cls in (5, 7):
            plan.model = {5: "y6", 7: "tri"}[cls]
            layout = {10: Y6B, 11: Y6F}.get(typ) if cls == 5 else None
        elif (cls, typ) in COPTER:
            plan.model, layout = COPTER[cls, typ]
        elif cls == 14 and typ == 1:
            plan.model = "deca"
            typ = 0
            plan.notes.append(_("This motor layout has no simulator model; the plus layout is simulated instead"))
        else:
            fallback = {1: "x", 2: "hexax", 3: "octa", 4: "octa-quad", 12: "dodeca-hexa", 14: "deca"}
            if cls not in fallback:
                raise SimError(_("There is no simulator model for this frame"))
            plan.model, typ = fallback[cls], {14: 0}.get(cls, 1)
            layout = OCTA_X if cls == 3 else None
            plan.notes.append(_("This motor layout has no simulator model; the standard X layout is simulated instead"))
        plan.defaults.update(FRAME_CLASS=cls, FRAME_TYPE=typ)
        if cls == 15:
            plan.defaults["SCR_ENABLE"] = 1
        size, auw = air.get("wheelbase_mm"), air.get("auw_g")
        start = int(float(air.get("motor_output_start") or 1))
        if start != 1:
            plan.keep_outputs = True
            plan.notes.append(_("The simulated motors are always on outputs 1 to {n}: the output assignment of the build is not written", n=motors))
    bat, prop = part["battery"], part["propeller"]
    if auw and bat.get("cells") and bat.get("capacity_mah") and prop.get("diameter_in"):
        amps = part["motor"].get("max_current_a")
        plan.physics = physics(float(auw), float(prop["diameter_in"]), motors, float(bat["cells"]), float(bat["capacity_mah"]), bat.get("chemistry") or "lipo",
                               got.get(pre + "THST_EXPO", 0.65), float(amps) if amps else None, float(size) if size else None,
                               (got.get(pre + "PWM_MIN", 1000), got.get(pre + "PWM_MAX", 2000)))
        if plan.physics["hoverThrOut"] >= 0.8:
            plan.notes.append(_("By calculation the motors can hardly lift this weight: hover needs 80 % throttle or more"))
        elif not amps:
            plan.notes.append(_("The maximum motor current is not entered: hover throttle is assumed to be 35 %"))
    else:
        plan.notes.append(_("Weight, battery or propeller are not entered: a standard 3 kg airframe is simulated"))
        plan.physics = {"maxVoltage": got[pre + "BAT_VOLT_MAX"]} if pre + "BAT_VOLT_MAX" in got else {}
    if layout:
        _positions(plan, layout, dist)
    if got.get("BATT_MONITOR"):
        plan.defaults["BATT_MONITOR"] = 4
    ports = sorted(int(m[1]) for n, v in got.items() if (m := re.fullmatch(r"SERIAL(\d)_PROTOCOL", n)) and v == 5)
    if ports:
        plan.gps = {n: i for i, n in enumerate(ports[:2], 1) if 1 <= n <= 8}
        plan.defaults.update({f"SERIAL{n}_PROTOCOL": 5 for n in plan.gps})
    elif not catalog.instances(components.get("gps")):
        plan.gps = {}
    if part["optical_flow"]:
        plan.defaults["SIM_FLOW_ENABLE"] = 1
    plan.has_frame = True
    return plan, result


def _vtol(plan: Plan, raw: dict, got: dict):
    air, _missing = catalog.normalize(next(c for c in catalog.load_catalog()["categories"] if c["id"] == "vtol_frame")["fields"], raw)
    how, lay = air["transition"], air["lift_layout"]
    model, layout = VTOL[lay]
    motors = quadplane.LAYOUT[lay][2]
    funcs = dict(SURFACES)
    lift = quadplane.TRI_FUNC if lay == "tri" else quadplane.MOTOR_FUNC[:motors]
    funcs.update({f - 33 + 5: f for f in lift})
    if lay == "tri":
        funcs[11] = 39
    if how in ("tilt_front", "tilt_front_vectored"):
        model = {("tri", "tilt_front"): "quadplane-tilttri", ("tri", "tilt_front_vectored"): "quadplane-tilttrivec"}.get((lay, how), "quadplane-tilt")
        if how == "tilt_front_vectored":
            funcs.pop(11, None)
            funcs.update({12: 76, 13: 75})
        else:
            funcs[12] = 41
            if lay != "tri":
                funcs[13] = 41
        plan.defaults.update({f"SERVO{n}_{k}": v for n in (12, 13) for k, v in (("MIN", 1000), ("MAX", 2000))})
        funcs[3] = 0
    elif how == "tilt_all":
        raise SimError(_("ArduPilot has no simulator model for an airframe where all motors tilt"))
    elif how == "tailsitter":
        if lay not in ("quad_x", "quad_plus"):
            raise SimError(_("Only tailsitters with four motors can be simulated"))
        model, layout = "quadplane-copter_tailsitter", X4 if lay == "quad_x" else None
        # tried with ArduPilot 4.7.3 and its own default parameters, without this program: full throttle, no lift
        plan.notes.append(_("The simulator model of ArduPilot for tailsitters does not take off: use it to check parameters and screens, not to fly"))
        funcs[3] = 0
    elif how == "none":
        funcs[3] = 0
    if air["surfaces"] in ("elevon", "vtail", "none"):
        if air["surfaces"] == "elevon":
            model += "-elevon"
            funcs.update({1: 77, 2: 78, 4: 0})
        elif air["surfaces"] == "vtail":
            model += "-vtail"
            funcs.update({2: 79, 4: 80})
        elif how == "tailsitter":
            funcs.update({1: 0, 2: 0, 4: 0})
    elif air["surfaces"] == "aileron_elevator":
        funcs[4] = 0
    plan.model = model
    used = {int(m[1]): v for n, v in got.items() if (m := re.fullmatch(r"SERVO(\d+)_FUNCTION", n))}
    if {n: v for n, v in used.items() if v} != {n: v for n, v in funcs.items() if v}:
        plan.keep_outputs = True
        plan.notes.append(_("The simulated aircraft has fixed outputs: the output assignment of the build is not written"))
    plan.defaults.update({f"SERVO{n}_FUNCTION": v for n, v in funcs.items()})
    return layout, motors, air


# Calibration a real vehicle gets on the bench. Everything else starts from the defaults of the firmware.
CALIBRATION = {
    "INS_ACCOFFS_X": 0.001, "INS_ACCOFFS_Y": 0.001, "INS_ACCOFFS_Z": 0.001, "INS_ACCSCAL_X": 1.001, "INS_ACCSCAL_Y": 1.001, "INS_ACCSCAL_Z": 1.001,
    "INS_ACC2OFFS_X": 0.001, "INS_ACC2OFFS_Y": 0.001, "INS_ACC2OFFS_Z": 0.001, "INS_ACC2SCAL_X": 1.001, "INS_ACC2SCAL_Y": 1.001,
    "INS_ACC2SCAL_Z": 1.001, **{f"COMPASS_OFS{n}_{a}": v for n in ("", "2", "3") for a, v in (("X", 5), ("Y", 13), ("Z", -18))},
    **{f"RC{n}_{k}": v for n in range(1, 9) for k, v in (("MIN", 1000), ("MAX", 2000), ("TRIM", 1000 if n == 3 else 1500))},
}

# =================================================== parameters that describe hardware a simulation does not have
KEEP = [
    (r"SERIAL0_.*", N_("the simulator is connected through this port")),
    (r"BATT2?_(VOLT_PIN|CURR_PIN|VOLT_MULT|AMP_PERVLT|AMP_OFFSET)", N_("the simulated battery sensor has its own scale")),
    (r"BATT[2-9A-G]_.*", N_("only one battery is simulated")),
    (r"AHRS_ORIENTATION", N_("the simulated autopilot is mounted straight")),
    (r"CAN_.*", N_("no CAN bus is simulated")),
    (r"BRD_(SAFETY_DEFLT|IO_DSHOT|HEAT_TARG|SER\d_RTSCTS)", N_("this belongs to the autopilot board")),
    (r"RNGFND\d_(PIN|SCALING|OFFSET|FUNCTION|ADDR)", N_("the simulated distance sensor has its own scale")),
]
REAL_BATTERY = (0, 3, 4)
REAL_GPS = (0, 1, 2)


def adapt(name: str, value: float, keep_outputs: bool = False) -> tuple[float | None, str | None]:
    """(value to write, reason). Value None: the simulator keeps its own. Reason None: written exactly as on a real vehicle."""
    for pattern, why in KEEP:
        if re.fullmatch(pattern, name):
            return None, _(why)
    if keep_outputs and re.fullmatch(r"SERVO\d+_(FUNCTION|REVERSED)", name):
        return None, _("the simulated airframe has fixed outputs")
    if name == "BATT_MONITOR" and int(value) not in REAL_BATTERY:
        return 4.0, _("simulated analog battery sensor instead of the real one")
    if re.fullmatch(r"GPS([12]?_TYPE|_TYPE2)", name) and int(value) not in REAL_GPS:
        return 1.0, _("simulated GPS receiver instead of the real one")
    if re.fullmatch(r"RNGFND\d_TYPE", name) and value:
        return 100.0, _("simulated distance sensor instead of the real one")
    if name == "FLOW_TYPE" and value:
        return 10.0, _("simulated optical flow sensor instead of the real one")
    return value, None


# ================================================================= the process
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def command_line(program: Path, plan: Plan, port: int, rc_port: int, home) -> list[str]:
    """Relative file names on purpose: the ':' of a Windows drive would be read as a separator."""
    model = plan.model + (":airframe.json" if plan.physics else "")
    lat, lon, alt = home
    args = [str(program), "--model", model, "--speedup", "1", "--home", f"{lat:.7f},{lon:.7f},{alt:.1f},0", "--defaults", "defaults.parm",
            "--sysid", str(SYSID), "--rc-in-port", str(rc_port), "--serial0", f"udpclient:127.0.0.1:{port}"]
    for n in range(1, 9):
        args += [f"--serial{n}", f"GPS{plan.gps[n]}" if n in plan.gps else "none:unused"]
    return args


class Simulator:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self._job = None                 # Windows: ends the simulator together with this program
        self.phase = "off"                    # off | downloading | starting | connecting | running | failed
        self.progress = 0.0
        self.error = ""
        self.url = ""
        self.plan: Plan | None = None
        self._run = 0

    # ------------------------------------------------------------- state
    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def busy(self) -> bool:
        return self.phase in ("downloading", "starting", "connecting")

    def linked(self, url: str | None) -> bool:
        """Is this link the simulator? Decides what is adapted, so it must never be true for a real vehicle."""
        return bool(self.url) and url == self.url and self.running

    def owned(self, url: str | None) -> bool:
        """The address of our simulator, also after the program has ended: such a link leads nowhere and may be closed."""
        return bool(self.url) and url == self.url

    def status(self) -> dict:
        if self.phase == "running" and not self.running:
            words = self.last_words()
            self.phase, self.error = "failed", _("The simulator has ended") + (f" ({words})" if words else "")
        plan = self.plan
        return {"phase": self.phase, "progress": round(self.progress, 2), "error": self.error, "running": self.running,
                "vehicle": plan.vehicle if plan else None, "model": plan.model if plan else None, "notes": list(plan.notes) if plan else []}

    def last_words(self) -> str:
        try:
            text = (self.folder / "simulator.log").read_text(encoding="utf-8", errors="replace").strip()
            return text.splitlines()[-1][:200] if text else ""
        except (OSError, AttributeError, IndexError):
            return ""

    # ------------------------------------------------------------- start / stop
    def start(self, components, options, firmware, connect, home=None, fresh=False) -> None:
        """Returns at once; status() tells how far it is. connect(url): opens the vehicle link."""
        with LOCK:
            if self.busy or self.running:
                raise SimError(_("The simulator is already running"))
            plan, result = make_plan(components, options, firmware)
            self.plan, self.error, self.progress, self.phase = plan, "", 0.0, "starting"
            self._run += 1
            run = self._run
        lua = result["files"] if result else []
        start_thread(self._work, run, plan, lua, home or HOME, fresh, connect)

    def _alive(self, run: int) -> bool:
        return run == self._run

    def _work(self, run, plan, files, home, fresh, connect) -> None:
        try:
            program = find_program(plan.vehicle)
            if program is None:
                with LOCK:
                    if not self._alive(run):             # stopped meanwhile: the phase stays "off"
                        return
                    self.phase = "downloading"

                def progress(done, _total):
                    if not self._alive(run):
                        raise SimError(_("Cancelled"))
                    self.progress = done
                program = download(plan.vehicle, progress)
            with LOCK:
                if not self._alive(run):
                    return
                self.phase = "starting"
                self._launch(program, plan, files, home, fresh)
                self.phase = "connecting"
            connect(self.url)
            with LOCK:
                if self._alive(run):
                    self.phase = "running"
        except Exception as e:  # noqa: BLE001
            with LOCK:              # without it a run that was stopped could end the program of the next one
                if self._alive(run):
                    words = self.last_words() if self.proc and not self.running else ""
                    self._kill()
                    self.phase, self.error = "failed", str(e) + (f" ({words})" if words else "")

    def _launch(self, program: Path, plan: Plan, files, home, fresh) -> None:
        slot = re.sub(r"[^\w+-]", "_", f"{plan.vehicle}-{plan.model}").replace("+", "plus")
        self.folder = folder = data_dir() / "vehicles" / slot      # parameters, missions and logs stay here, like on a real autopilot
        folder.mkdir(parents=True, exist_ok=True)
        if fresh:
            (folder / "eeprom.bin").unlink(missing_ok=True)
        platform_files.write_private(folder / "defaults.parm", "".join(f"{k} {v:g}\n" for k, v in {**CALIBRATION, **plan.defaults}.items()))
        platform_files.write_private(folder / "airframe.json", json.dumps(plan.physics, indent=1))
        (folder / "scripts").mkdir(exist_ok=True)
        for f in files:
            platform_files.write_private(folder / "scripts" / Path(f["name"]).name, f["content"])
        port = _free_port()
        self.url = f"udpin:127.0.0.1:{port}"
        extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
        with open(folder / "simulator.log", "wb") as log:
            self.proc = subprocess.Popen(command_line(program, plan, port, _free_port(), home), cwd=folder, env=platform_files.child_env(), stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT, close_fds=True, **extra)
        if WINDOWS:
            self._job = platform_files.end_with_us(int(self.proc._handle))

    def _kill(self) -> None:
        p, self.proc, self.url = self.proc, None, ""
        if p is None or p.poll() is not None:
            return
        if WINDOWS:           # after a reboot of the vehicle the program runs in a child process
            job, self._job = self._job, None
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
            platform_files.close_job(job)      # whatever taskkill did not reach
        else:
            p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(3)

    def stop(self) -> None:
        with LOCK:
            self._run += 1
            self._kill()
            self.phase, self.error = "off", ""


SIM = Simulator()
atexit.register(SIM.stop)
