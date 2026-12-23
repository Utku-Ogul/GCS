"""Rule engine (v2): part properties -> ArduCopter parameters.

A parameter value can come from three sources, in order of priority:
    3  custom parameter the user typed for the part (overrides)
    2  field bound directly to a parameter (`param:` in the schema)
    1  derived rule (the rule_* functions in this file)
A higher priority overrides a lower one (a note is added); different values at the same priority = conflict error.

Names are canonical (4.7); versions.py translates them to the target version.
The initial tune formulas are the maths of the Mission Planner "Initial Parameters" calculator.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import catalog, partspec, quadplane, versions
from .i18n import N_, _, catalog_text

PRIO_RULE, PRIO_FIELD, PRIO_OVERRIDE = 1, 2, 3

MOTOR_COUNT = {1: 4, 2: 6, 3: 8, 4: 8, 5: 6, 7: 3, 12: 12, 14: 10}
MOT_PWM_TYPE = {"pwm": 0, "oneshot": 1, "oneshot125": 2, "brushed": 3, "dshot150": 4, "dshot300": 5, "dshot600": 6}
DSHOT = {"dshot150", "dshot300", "dshot600"}
CHEMISTRY = {"lipo": (4.2, 3.3), "lipohv": (4.35, 3.3), "liion": (4.1, 2.8), "lifepo4": (3.65, 2.8)}

SERIAL_RANGEFINDERS = {20, 19, 27, 8, 11, 37, 35, 42, 45, 47, 41, 43, 26, 12, 29, 13, 17, 31, 18}
CAN_RANGEFINDERS = {24: 1, 33: 7, 34: 11, 38: 13, 39: 14, 44: 14}     # type -> CAN protocol
RADAR_CAN_BITRATE = 500000       # NanoRadar and Hexsoon radars (ArduPilot wiki)
I2C_RANGEFINDERS = {25, 7, 16, 15, 21, 14, 46, 48, 40, 28, 3, 2}
RC_OPTIONS_DEFAULT = 32          # ArduPilot default: bit5
YAW_GPS_TYPES = {17, 18, 22, 23, 25, 26}   # GPS roles that provide a heading

P_MAVLINK2, P_GPS, P_RANGEFINDER, P_ESC_TELEM, P_FLOW, P_RCIN = 2, 5, 9, 16, 18, 23
MOTOR_FUNC = [33, 34, 35, 36, 37, 38, 39, 40, 82, 83, 84, 85]   # SERVOn_FUNCTION: Motor1..12


@dataclass
class Param:
    name: str
    value: float
    source: str
    reason: str
    prio: int = PRIO_RULE
    bits: int | None = None
    base: float | None = None


@dataclass
class Builder:
    params: dict[str, Param] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)     # "caution" level
    critical: list[str] = field(default_factory=list)     # "critical" but does not block the output
    notes: list[str] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    used_ports: dict[int, str] = field(default_factory=dict)
    part_serial: dict[str, int] = field(default_factory=dict)
    can_ports: dict[int, int] = field(default_factory=dict)     # CAN port -> protocol
    can_drivers: dict[int, int] = field(default_factory=dict)   # protocol -> driver number
    ports: dict[str, int] = field(default_factory=dict)
    vehicle: str = "copter"
    version: str = versions.DEFAULT_VERSION
    gps_ports: list[int] = field(default_factory=list)
    derived: list[dict] = field(default_factory=list)     # values calculated from the part labels

    def set(self, name: str, value, source: str, reason: str, prio: int = PRIO_RULE) -> None:
        if self.vehicle == "plane" and prio != PRIO_OVERRIDE:     # the user types the real name
            name, value = quadplane.plane_param(name, value)
            if name is None:
                return
        value = float(value)
        old = self.params.get(name)
        if old:
            same = math.isclose(old.value, value, rel_tol=1e-6, abs_tol=1e-9)
            if prio < old.prio:
                return
            if prio > old.prio:
                if not same:
                    self.notes.append(_("{name}: the '{source}' value ({v:g}) overrode the '{source2}' suggestion ({old:g})", name=name, source=source, v=value, source2=old.source, old=old.value))
            elif not same and old.bits is None:
                self.errors.append(
                    _("Conflict: for {name} '{source}' wants {old:g}, '{source2}' wants {v:g}", name=name, source=old.source, old=old.value, source2=source, v=value))
                return
        self.params[name] = Param(name, value, source, reason, prio)

    def set_bits(self, name: str, bits: int, source: str, reason: str, base: int) -> None:
        old = self.params.get(name)
        if old and old.bits is not None:
            old.bits |= bits
            old.value = float(int(old.base) | old.bits)
            old.reason += f"; {reason}"
            return
        if old:   # the user gave an explicit value
            return
        self.params[name] = Param(name, float(base | bits), source, reason, bits=bits, base=base)

    def uart(self, port_label: str, source: str) -> int | None:
        if not port_label:
            self.errors.append(_("{source}: select a serial port", source=source))
            return None
        n = self.ports.get(port_label.upper())
        if n is None:
            self.errors.append(_("{source}: port '{port_label}' is not defined on the flight controller (available: {available})", source=source, port_label=port_label, available=', '.join(self.ports) or '-'))
            return None
        if n in self.used_ports:
            self.errors.append(_("{source}: {port_label} (SERIAL{n}) is already used by '{n2}'", source=source, port_label=port_label, n=n, n2=self.used_ports[n]))
            return None
        self.used_ports[n] = source
        self.part_serial.setdefault(source, n)
        return n

    def serial(self, port_label: str, protocol: int, baud, source: str, what: str) -> int | None:
        n0 = self.ports.get((port_label or "").upper())
        cur = self.params.get(f"SERIAL{n0}_PROTOCOL") if n0 else None
        if n0 in self.used_ports and cur is not None and int(cur.value) == protocol and protocol in SHAREABLE_PROTOCOLS:
            self.part_serial.setdefault(source, n0)
            if baud is not None:            # another speed is reported as a conflict: both devices share the line
                self.set(f"SERIAL{n0}_BAUD", baud, source, _("{what} baud", what=what))
            return n0                       # the same protocol (MSP/MAVLink) can share one port
        n = self.uart(port_label, source)
        if n:
            self.set(f"SERIAL{n}_PROTOCOL", protocol, source, f"{port_label} -> {what}")
            if baud is not None:
                self.set(f"SERIAL{n}_BAUD", baud, source, _("{what} baud", what=what))
        return n


@dataclass
class Part:
    """One instance of a category (e.g. the 2nd GPS)."""
    cat: str
    n: int                 # starts at 1
    values: dict
    label: str             # "GPS #2" or "GPS"

    def __getitem__(self, k):
        return self.values[k]

    def get(self, k, d=None):
        v = self.values.get(k, d)
        return d if v is None else v


# =============================================================================
# General: field -> parameter and custom parameters
# =============================================================================

def apply_field_params(b: Builder, part: Part) -> None:
    for f in catalog.visible_fields(part.cat, part.values):
        pname = f.get("param")
        value = part.values.get(f["id"])
        if not pname or value is None or isinstance(value, (list, str)):
            continue
        if "{s}" in pname and part.label not in b.part_serial:
            b.warnings.append(_("{label}: '{f}' depends on a serial port but no port could be assigned; not applied", label=part.label, f=catalog_text(f["label"])))
            continue
        name = pname.format(n=part.n, b="" if part.n == 1 else str(part.n), s=b.part_serial.get(part.label, 0))
        if b.vehicle == "plane" and quadplane.failsafe_choice(b, part, f, name, int(value)):
            continue
        b.set(name, float(value) * f.get("scale", 1), part.label, catalog_text(f["label"]), PRIO_FIELD)


def apply_overrides(b: Builder, part: Part, raw: dict) -> None:
    values, errors = catalog.parse_overrides(raw.get("_overrides", ""))
    b.errors += [f"{part.label}: {e}" for e in errors]
    for name, v in values.items():
        name, v = versions.to_version(name, v, versions.DEFAULT_VERSION)      # the name of any version -> canonical, like the rules
        b.set(name, v, _("{label} (custom)", label=part.label), _("User-defined parameter"), PRIO_OVERRIDE)


CAN_PROTO_NAME = {1: "DroneCAN", 7: "Ainstein USD1", 11: "Benewake", 13: "TOFSense", 14: "Radar"}


def _require_can(b: Builder, fc: Part, port: int, source: str, protocol: int = 1) -> int | None:
    """Binds a CAN port to a driver; the same protocol shares the same driver. Returns the driver number (CAN_Dn)."""
    port = int(port or 1)
    if int(fc.get("can_ports", 0)) < port:
        b.errors.append(_("{source}: wants CAN{port} but the flight controller has {get} CAN ports", source=source, port=port, get=int(fc.get('can_ports', 0))))
        return None
    prev = b.can_ports.get(port)
    if prev is not None and prev != protocol:
        b.errors.append(_("{source}: CAN{port} is already used for {prev}; {protocol} must be connected to another "
                          "CAN port", source=source, port=port, prev=CAN_PROTO_NAME.get(prev, prev), protocol=CAN_PROTO_NAME.get(protocol, protocol)))
        return None
    b.can_ports[port] = protocol
    drv = b.can_drivers.setdefault(protocol, len(b.can_drivers) + 1)
    name = CAN_PROTO_NAME.get(protocol, str(protocol))
    b.set(f"CAN_P{port}_DRIVER", drv, source, _("CAN{port} port -> driver {drv} ({name})", port=port, drv=drv, name=name))
    b.set(f"CAN_D{drv}_PROTOCOL", protocol, source, _("CAN driver {drv}: {name}", drv=drv, name=name))
    return drv


# =============================================================================
# Frame / motors
# =============================================================================

def motor_count(frame: Part) -> int:
    if frame.get("outputs"):
        return len(frame["outputs"])
    if int(frame["frame_class"]) == 15:
        return len(frame.get("motors", []))
    return MOTOR_COUNT.get(int(frame["frame_class"]), 4)


SHAREABLE_PROTOCOLS = {32, 1, 2}     # MSP, MAVLink1/2: several devices/streams may share a port


def motor_functions(frame: Part) -> list[tuple[int, int, str]]:
    """[(output, SERVOn_FUNCTION, description)] — all motor outputs of the frame (and the tricopter tail servo)."""
    start = int(frame.get("motor_output_start", 1))
    if int(frame["frame_class"]) == 7:      # AP_MotorsTri: motors 1, 2, 4 + tail servo on channel 7
        return [(start, 33, "Motor1"), (start + 1, 34, "Motor2"), (start + 3, 36, "Motor4"),
                (start + 6, 39, _("Tail yaw servo (Motor7 function)"))]
    return [(out, MOTOR_FUNC[i], f"Motor{i + 1}") for i, out in enumerate(motor_outputs(frame))]


def motor_outputs(frame: Part) -> list[int]:
    if frame.get("outputs"):          # QuadPlane: explicit outputs
        return list(frame["outputs"])
    start = int(frame.get("motor_output_start", 1))
    if int(frame["frame_class"]) == 7:      # motors 1, 2 and 4 (see motor_functions)
        return [start, start + 1, start + 3]
    return [start + i for i in range(motor_count(frame))]


def custom_frame_lua(frame: Part) -> str:
    """ArduPilot Scripting Matrix script for a custom frame.

    The factors are the same as in AP_MotorsMatrix::add_motor():  roll = cos(angle+90°) = -sin(angle),
    pitch = cos(angle); yaw: CCW = +1, CW = -1 (AP_MOTORS_MATRIX_YAW_FACTOR_*).
    The distance factor scales roll/pitch; ArduPilot normalises during init().
    """
    motors = frame["motors"]
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", str(frame.get("custom_name", "custom")))      # one line: it is also used in a comment
    lines = [
        "-- Generated by GCS Parts Configurator: custom motor matrix",
        f"-- Frame: {name}   number of motors: {len(motors)}",
        "-- Location: SD card APM/scripts/  |  FRAME_CLASS=15, SCR_ENABLE=1, then reboot",
        "-- add_motor_raw(motor_no(0..), roll, pitch, yaw, test_order)",
        "",
    ]
    for i, m in enumerate(motors):
        a = math.radians(m["angle"])
        roll = round(math.cos(a + math.pi / 2) * m["dist"], 4) + 0.0   # -0 -> 0
        pitch = round(math.cos(a) * m["dist"], 4) + 0.0
        yaw = 1 if m["dir"] == "ccw" else -1
        lines.append(f"MotorsMatrix:add_motor_raw({i}, {roll:g}, {pitch:g}, {yaw}, {i + 1})"
                     f"  -- M{i + 1}: {m['angle']:g}°, {m['dir'].upper()}")
        if abs(m.get("throttle", 1) - 1) > 1e-6:
            lines.append(f"MotorsMatrix:set_throttle_factor({i}, {m['throttle']:g})")
    name = name.replace("\\", "\\\\").replace('"', "'")
    lines += ["", f'assert(MotorsMatrix:init({len(motors)}), "MotorsMatrix failed to initialise")',
              f'motors:set_frame_string("{name}")', ""]
    return "\n".join(lines)


# Layouts (FRAME_TYPE) that AP_MotorsMatrix.cpp has for a FRAME_CLASS. With another one the vehicle does not arm: "Check frame class and type".
# Y6 (5) and tri (7) take every one.
LAYOUTS = {1: {0, 1, 2, 3, 4, 5, 6, 12, 13, 14, 16, 17, 18, 19}, 2: {0, 1, 3, 13, 14}, 3: {0, 1, 2, 3, 13, 14, 15},
           4: {0, 1, 2, 3, 12, 14, 18, 20, 21}, 12: {0, 1}, 14: {0, 1, 14}}


def rule_frame(b: Builder, frame: Part, esc: Part) -> None:
    cls = int(frame["frame_class"])
    layout = frame.get("frame_type")
    if cls in LAYOUTS and layout is not None and int(layout) not in LAYOUTS[cls]:
        b.errors.append(_("Frame: ArduPilot does not have this motor layout for this frame class, the vehicle would not arm"))
    if cls == 15:
        motors = frame.get("motors", [])
        if len(motors) < 3:
            b.errors.append(_("Custom frame: define at least 3 motors"))
            return
        if len(motors) > len(MOTOR_FUNC):
            b.errors.append(_("Custom frame: at most {MOTOR_FUNC} motors", MOTOR_FUNC=len(MOTOR_FUNC)))
            return
        b.set("SCR_ENABLE", 1, _("Frame"), _("The custom motor matrix is defined by a Lua script"))
        b.files.append({"name": "APM/scripts/gcs_frame.lua", "content": custom_frame_lua(frame),
                        "help": _("Copy it to the APM/scripts/ folder on the SD card (create it if missing).")})
        cw = sum(m["dir"] == "cw" for m in motors)
        if cw != len(motors) - cw:
            b.warnings.append(_("Custom frame: {cw} CW / {cw2} CCW motors — the yaw torque may be unbalanced", cw=cw, cw2=len(motors) - cw))
        b.notes.append(_("Custom frame: copy the script to the SD card and reboot, then verify the position and "
                         "direction of every motor with Motor Test."))
    start = int(frame.get("motor_output_start", 1))
    if esc["protocol"] != "dronecan":
        for out, func, what in motor_functions(frame):
            b.set(f"SERVO{out}_FUNCTION", func, _("Frame"), _("Output {out} -> {what}", out=out, what=what))
    if start != 1 and esc["protocol"] != "dronecan":
        b.warnings.append(_("Motors start at output {start}: if old motor functions remain on outputs 1-{start2}, set "
                            "SERVOn_FUNCTION=0.", start=start, start2=start - 1))


def rule_esc_motor(b: Builder, frame: Part, esc: Part, motor: Part, fc: Part) -> None:
    arm, low = motor.get("spin_arm"), motor.get("spin_min")
    if (0.1 if arm is None else arm) > (0.15 if low is None else low):          # defaults of AP_MotorsMulticopter
        b.errors.append(_("Motor: MOT_SPIN_ARM must not be above MOT_SPIN_MIN, the vehicle would not arm"))
    proto = esc["protocol"]
    outs = motor_outputs(frame)
    mask = sum(1 << (o - 1) for o in outs)
    if proto == "dronecan":
        drv = _require_can(b, fc, esc.get("can_port", 1), "ESC") or 1
        b.set(f"CAN_D{drv}_UC_ESC_BM", mask if b.vehicle == "plane" else sum(1 << (o - outs[0]) for o in outs), "ESC", f"DroneCAN ESC 1-{len(outs)}")
        if esc.get("hobbywing_can"):
            b.set_bits(f"CAN_D{drv}_UC_OPTION", 1 << 7, "ESC", _("Hobbywing DroneCAN ESC support"), 0)
        b.notes.append(_("DroneCAN ESC: the ESC node IDs / ESC indexes must be set in motor order."))
        _rpm_notch(b, _("DroneCAN ESC status message (RPM)"))
        return

    b.set("MOT_PWM_TYPE", MOT_PWM_TYPE[proto], "ESC", _("ESC protocol {proto}", proto=proto))
    if proto not in DSHOT:
        if esc.get("pwm_min"):
            b.set("MOT_PWM_MIN", esc["pwm_min"], "ESC", _("ESC lower limit"))
        if esc.get("pwm_max"):
            b.set("MOT_PWM_MAX", esc["pwm_max"], "ESC", _("ESC upper limit"))
        if (esc.get("pwm_min") or 1000) >= (esc.get("pwm_max") or 2000):
            b.errors.append(_("ESC: the lower PWM limit must be below the upper one, the vehicle would not arm"))
        if proto == "brushed":
            b.notes.append(_("Brushed motors: the outputs switch the motor directly, no ESC calibration is needed."))
        else:
            b.notes.append(_("PWM ESCs need an ESC calibration."))
        return

    edt = bool(esc.get("edt"))
    if edt and not esc.get("bidir"):
        b.warnings.append(_("ESC: EDT is sent over bidirectional DShot, without it nothing arrives"))
    b.set("SERVO_DSHOT_ESC", {"blheli32": 3 if edt else 1, "blheli_s": 4 if edt else 2, "unknown": 0}[esc["firmware"]],
          "ESC", _("ESC firmware {v}{edt}", v=esc['firmware'], edt=' + EDT' if edt else ''))
    if fc.get("iomcu"):
        if max(outs) <= 8:
            b.set("BRD_IO_DSHOT", 1, _("Flight controller"), _("DShot on the MAIN outputs (IO processor)"))
    try:
        reversed_ = sorted(set(catalog.parse_motor_list(esc.get("reversed", ""))))
    except ValueError as e:
        b.errors.append(f"ESC: {e}")
        reversed_ = []
    if reversed_ and esc["firmware"] == "unknown":
        b.warnings.append(_("ESC: reversing with DShot commands needs a known ESC firmware; swap two motor wires instead"))
        reversed_ = []
    if reversed_:
        bad = [m for m in reversed_ if not 1 <= m <= len(outs)]
        if bad:
            b.errors.append(_("ESC: invalid reversed motor number {bad} (1-{outs})", bad=bad, outs=len(outs)))
        else:
            b.set("SERVO_BLH_RVMASK", sum(1 << (outs[m - 1] - 1) for m in reversed_), "ESC",
                  _("Motors reversed with DShot: {reversed}", reversed=', '.join(map(str, reversed_))))

    rpm = False
    if esc.get("bidir"):
        b.set("SERVO_BLH_BDMASK", mask, "ESC", _("Outputs {outs}-{outs2} bidirectional DShot", outs=outs[0], outs2=outs[-1]))
        rpm = True
        if fc.get("iomcu") and max(outs) <= 8:
            b.warnings.append(_("Bidirectional DShot is not supported on the MAIN outputs of every board with an IO "
                                "processor; check the board notes (if needed move the motors to AUX and change 'First "
                                "motor output')."))
    if esc.get("serial_telem"):
        b.serial(esc.get("telem_port"), P_ESC_TELEM, None, "ESC", _("ESC telemetry"))
        b.set("SERVO_BLH_AUTO", 1, "ESC", _("BLHeli telemetry/passthrough on the motor outputs"))
        b.set("SERVO_BLH_TRATE", 10, "ESC", _("ESC telemetry request rate (Hz, 0 = off)"))
        rpm = True
    if rpm:
        if motor.get("poles") is None:
            b.errors.append(_("Motor: the number of magnet poles is needed for RPM telemetry (count the magnets)"))
            return
        b.set("SERVO_BLH_POLES", motor["poles"], "Motor", _("Pole count for the RPM calculation"))
        _rpm_notch(b, _("ESC telemetry"))


def _rpm_notch(b: Builder, what: str) -> None:
    b.set("INS_HNTCH_ENABLE", 1, "ESC", _("Harmonic notch filter with RPM ({what})", what=what))
    b.set("INS_HNTCH_MODE", 3, "ESC", _("Notch frequency source: ESC telemetry"))
    b.set("INS_HNTCH_REF", 1, "ESC", _("Reference scale in ESC telemetry mode"))
    b.set("INS_HNTCH_OPTS", 2, "ESC", _("Multi-Source: separate notch per motor"))
    b.notes.append(_("The notch frequency (INS_HNTCH_FREQ/BW) must be set from the FFT of the first flight log."))


# =============================================================================
# Power
# =============================================================================

def battery_cell_volts(bat: Part) -> tuple[float, float]:
    vmax, vmin = CHEMISTRY[bat["chemistry"]]
    return bat.get("cell_max_v", vmax), bat.get("cell_min_v", vmin)


def rule_power(b: Builder, bats: list[Part], pms: list[Part], fc: Part, esc: Part, motor: Part) -> None:
    if len(pms) < len(bats):
        b.warnings.append(_("There are {bats} batteries but {pms} power modules: the extra ones are not monitored", bats=len(bats), pms=len(pms)))
    for pm in pms:
        p = "BATT" if pm.n == 1 else f"BATT{pm.n}"
        monitor = int(pm["monitor"])
        b.set(f"{p}_MONITOR", monitor, pm.label, _("Battery measurement type"))
        if monitor in (3, 4):
            if pm.get("use_board_sensor"):
                vm, ap = fc.get("board_volt_mult"), fc.get("board_amp_pervlt")
                if vm is None:
                    b.warnings.append(_("{label}: the flight controller's built-in sensor multiplier is unknown; the board default "
                                        "is kept", label=pm.label))
                else:
                    b.set(f"{p}_VOLT_MULT", vm, _("Flight controller"), _("Built-in voltage sensor multiplier"))
                if monitor == 4 and ap is not None:
                    b.set(f"{p}_AMP_PERVLT", ap, _("Flight controller"), _("Built-in current sensor multiplier"))
            else:
                if pm.get("volt_mult") is None:
                    b.warnings.append(_("{label}: the voltage multiplier (VOLT_MULT) is unknown — the board default is kept", label=pm.label))
                else:
                    b.set(f"{p}_VOLT_MULT", pm["volt_mult"], pm.label, _("Voltage divider multiplier"))
                if monitor == 4 and pm.get("amp_per_volt") is None:
                    b.warnings.append(_("{label}: the current sensor multiplier (AMP_PERVLT) is unknown — the board/ESC default is "
                                        "kept; calibrate the current measurement with a clamp meter", label=pm.label))
                elif monitor == 4:
                    b.set(f"{p}_AMP_PERVLT", pm["amp_per_volt"], pm.label, _("Current sensor multiplier"))
                    if pm.get("amp_offset") is not None:
                        b.set(f"{p}_AMP_OFFSET", pm["amp_offset"], pm.label, _("Current sensor zero offset"))
            pins = [("volt_pin", "VOLT_PIN"), ("curr_pin", "CURR_PIN")]
            for fid, suffix in pins:
                v = pm.get(fid)
                if v is None and pm.n == 1:
                    v = fc.get(f"batt_{fid}")
                if v is not None and (suffix == "VOLT_PIN" or monitor == 4):
                    b.set(f"{p}_{suffix}", v, pm.label, _("Analog input pin"))
            if pm.n > 1 and (pm.get("volt_pin") is None):
                b.errors.append(_("{label}: a voltage pin is needed for the second analog module", label=pm.label))
            if pm.get("needs_calibration"):
                b.warnings.append(_("{label}: VOLT_MULT / AMP_PERVLT must be calibrated with a multimeter and a current measurement.", label=pm.label))
        elif monitor == 8:
            _require_can(b, fc, pm.get("can_port", 1), pm.label)
        elif monitor == 9 and esc.get("bidir") and not (esc.get("edt") or esc.get("serial_telem")):
            b.errors.append(_("{label}: bidirectional DShot alone reports only the RPM; the voltage needs Extended DShot Telemetry (EDT) "
                              "or the serial telemetry wire", label=pm.label))
        elif monitor == 9 and not (esc.get("bidir") or esc.get("serial_telem") or esc["protocol"] == "dronecan"):
            b.errors.append(_("{label}: ESC telemetry measurement is selected but there is no ESC telemetry", label=pm.label))
        if pm.get("max_cells") and bats and pm.n <= len(bats) and bats[pm.n - 1].get("cells", 0) > pm["max_cells"]:
            b.errors.append(_("{label}: the module supports up to {pm:g}S, the battery is {n:g}S", label=pm.label, pm=pm['max_cells'], n=bats[pm.n - 1]['cells']))

    for bat in bats:
        p = "BATT" if bat.n == 1 else f"BATT{bat.n}"
        if bat.n > len(pms) or int(pms[bat.n - 1]["monitor"]) == 0:
            if bat.n == 1:
                b.critical.append(_("Battery: no power module — the battery failsafe does not work, the vehicle falls when the "
                                    "battery runs out."))
            continue
        cells = int(bat["cells"])
        vmax, vmin = battery_cell_volts(bat)
        src = f"{bat.label} {cells}S {bat['chemistry']}"
        arm = round((cells - 1) * 0.1 + (vmin + 0.3) * cells, 2)
        if arm >= round(vmax * cells, 2):
            b.errors.append(_("{label}: the cell limits do not fit together: {arm:g} V are needed for takeoff, a full battery has {full:g} V",
                              label=bat.label, arm=arm, full=round(vmax * cells, 2)))
            continue
        b.set(f"{p}_CAPACITY", bat["capacity_mah"], src, _("Battery capacity"))
        b.set(f"{p}_ARM_VOLT", arm, src, _("Minimum voltage for takeoff"))
        b.set(f"{p}_LOW_VOLT", round((vmin + 0.3) * cells, 2), src, _("Low: {vmin:.2f} V per cell", vmin=vmin + 0.3))
        b.set(f"{p}_CRT_VOLT", round((vmin + 0.2) * cells, 2), src, _("Critical: {vmin:.2f} V per cell", vmin=vmin + 0.2))
        if bat.n == 1:
            b.set("MOT_BAT_VOLT_MAX", round(vmax * cells, 2), src, _("{cells} × {vmax} V (fully charged)", cells=cells, vmax=vmax))
            b.set("MOT_BAT_VOLT_MIN", round(vmin * cells, 2), src, _("{cells} × {vmin} V (empty)", cells=cells, vmin=vmin))
            for part in (esc, motor):
                mx = part.get("cells_max")
                if mx and cells > mx:
                    b.errors.append(_("{label}: supports up to {mx:g}S, the battery is {cells}S", label=part.label, mx=mx, cells=cells))
            mn = motor.get("cells_min")
            if mn and cells < mn:
                b.warnings.append(_("Motor: at least {mn:g}S is recommended, the battery is {cells}S", mn=mn, cells=cells))


# =============================================================================
# Initial tune
# =============================================================================

def _interp(x: float, pts: list[tuple[float, float]]) -> float:
    pts = sorted(pts)
    if x <= pts[0][0]:
        (x0, y0), (x1, y1) = pts[0], pts[1]
    elif x >= pts[-1][0]:
        return pts[-1][1]
    else:
        i = next(k for k in range(1, len(pts)) if x <= pts[k][0])
        (x0, y0), (x1, y1) = pts[i - 1], pts[i]
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def initial_tune_values(d: float) -> tuple[float, float, float, float]:
    """Initial values from the propeller diameter (inch) — ArduPilot wiki "Setting up for Tuning" table:
    INS_GYRO_FILTER 80/40/20 Hz (5/10/20"), ATC_ACC_P/R_MAX 1100/500/200 (10/20/30"), ATC_ACC_Y_MAX: Mission Planner formula max(80, 360 - 9·d) (4.7 wiki 10"=270; the old table 200/100/90),
    MOT_THST_EXPO 0.55/0.65/0.75 (5/10/20"+, above 0.75 is not recommended). Linear interpolation between the table points;
    below 10" the Mission Planner helper formula for P/R (at most 1800), extended with the same slope for yaw.
    Returns: (acc_p, acc_y [deg/s/s], gyro [Hz], expo)"""
    if d >= 10:
        acc_p = _interp(d, [(10, 1100), (20, 500), (30, 200)])
    else:
        mp = (-2.613267 * d ** 3 + 343.39216 * d ** 2 - 15083.7121 * d + 235771) / 100
        acc_p = min(1800.0, mp * 1100 / 1166.6)      # MP curve, joined to the wiki value at 10"
    acc_y = max(80.0, -9.0 * d + 360.0)               # MP formula; 4.7 wiki 10" = 270
    gyro = max(20.0, min(100.0, 400.0 / d))           # 5"=80, 10"=40, 20"=20; upper limit 100 Hz for small propellers
    expo = max(0.2, min(0.75, 0.65 + 0.1 * math.log2(d / 10)))
    return round(acc_p, -1), round(acc_y), float(round(gyro)), round(expo, 2)


def hover_share(frame: Part, motor: Part) -> float | None:
    """Share of the max thrust needed to hover, if weight and thrust are known."""
    auw, thrust = frame.get("auw_g"), motor.get("max_thrust_g")
    return auw / (thrust * motor_count(frame)) if auw and thrust else None


def rule_initial_tune(b: Builder, prop: Part, motor: Part, esc: Part, opts: dict, hover: float | None = None, vectored: bool = False) -> None:
    if not opts.get("initial_tune"):
        return
    d = float(prop["diameter_in"])
    src = _("Propeller {d:g}\"", d=d)
    acc_p, acc_y, gyro, expo = initial_tune_values(d)
    flt = max(10.0, gyro / 2)
    if b.vehicle == "plane":
        acc_y = quadplane.initial_yaw_acceleration(d)

    b.set("ATC_ACC_P_MAX", acc_p, src, _("Pitch acceleration limit (wiki: 10\"=1100, 20\"=500, 30\"=200)"))
    b.set("ATC_ACC_R_MAX", acc_p, src, _("Roll acceleration limit (wiki table)"))
    b.set("ATC_ACC_Y_MAX", acc_y, src, _("Yaw acceleration limit (QuadPlane tuning guide)") if b.vehicle == "plane" else
          _("Yaw acceleration limit (MP formula 360 - 9·diameter)"))
    b.set("ACRO_Y_RATE", round(0.5 * acc_y * 100 / 4500 * 45, 1), src, _("Acro yaw rate (ACRO_YAW_P × 45)"))
    b.set("INS_GYRO_FILTER", gyro, src, _("Gyro low-pass filter"))
    b.set("INS_ACCEL_FILTER", 10, src, _("Accelerometer filter"))
    for axis in ("PIT", "RLL"):
        b.set(f"ATC_RAT_{axis}_FLTD", flt, src, _("D filter = gyro filter / 2"))
        b.set(f"ATC_RAT_{axis}_FLTT", flt, src, _("Target filter = gyro filter / 2"))
        b.set(f"ATC_RAT_{axis}_FLTE", 0, src, _("Error filter off"))
    b.set("ATC_RAT_YAW_FLTD", 0, src, _("Yaw D filter off"))
    b.set("ATC_RAT_YAW_FLTT", flt, src, _("Yaw target filter"))
    b.set("ATC_RAT_YAW_FLTE", 2 if b.vehicle != "plane" else 0 if vectored else 2.5, src, _("Yaw error filter"))
    b.set("ATC_THR_MIX_MAN", 0.1, src, _("For the first flight; 0.5 afterwards"))
    if hover:
        # On the low side on purpose: a start value above the real one makes the vehicle jump at takeoff.
        b.set("MOT_THST_HOVER", round(min(0.5, max(0.125, hover * 0.8)), 3), "Motor",
              _("80 % of weight / max thrust ({share:.0f} %); learned in flight", share=hover * 100))
    else:
        b.set("MOT_THST_HOVER", 0.2, src, _("Initial value; learned in flight"))
    if esc.get("tmotor_curve"):          # these ESCs make the thrust nearly linear themselves; it does not depend on the motor
        b.set("MOT_THST_EXPO", 0.2, "ESC", _("Thrust curve of T-Motor Flame/Alpha ESCs"))
        if not esc.get("pwm_min"):
            b.set("MOT_PWM_MIN", 1100, "ESC", _("T-Motor recommendation"))
        if not esc.get("pwm_max"):
            b.set("MOT_PWM_MAX", 1940, "ESC", _("T-Motor recommendation"))
    else:
        b.set("MOT_THST_EXPO", expo, src, _("Thrust curve (wiki: 5\"=0.55, 10\"=0.65, 20\"+=0.75)"))
    if b.vehicle == "plane":
        b.notes.append(_("After the first test flight set Q_A_THR_MIX_MAN=0.5 and run QAUTOTUNE."))
        return
    b.notes.append(_("After the first test flight set ATC_THR_MIX_MAN=0.5 and run AutoTune."))


# =============================================================================
# Sensors and links
# =============================================================================

MIN_BASELINE_M = 0.05           # AP_GPS_Backend::calculate_moving_base_yaw


def number_gps(b: Builder, gpss: list[Part]) -> None:
    """ArduPilot calls the receiver on the lowest SERIAL port with the GPS protocol GPS1, whatever the order of the cards is. With the type and
    antenna position under the wrong number the heading of a moving baseline is wrong by 180°."""
    uart = [g for g in gpss if g["interface"] == "uart" and b.ports.get(str(g["port"]).upper()) is not None]
    by_port = sorted(uart, key=lambda g: b.ports[str(g["port"]).upper()])
    for g, n in zip(by_port, [g.n for g in uart]):
        if g.n != n:
            b.notes.append(_("{label}: for ArduPilot this is GPS{n}, it numbers the receivers by their SERIAL port ({port})", label=g.label, n=n, port=g["port"]))
        g.n = n


def rule_gps(b: Builder, gpss: list[Part], fc: Part, opts: dict) -> None:
    if not gpss:
        b.warnings.append(_("No GPS: the Loiter/RTL/Auto modes cannot be used."))
        return
    number_gps(b, gpss)
    yaw_gps = []
    for g in gpss:
        iface, t = g["interface"], int(g["gps_type"])
        if iface == "dronecan":
            if t not in (9, 22, 23):
                b.errors.append(_("{label}: with a DroneCAN connection the type must be DroneCAN / DroneCAN Moving Baseline", label=g.label))
            _require_can(b, fc, g.get("can_port", 1), g.label)
        elif t in (9, 22, 23):
            b.errors.append(_("{label}: a DroneCAN type is selected but the connection is not DroneCAN", label=g.label))
        if iface == "uart":
            b.serial(g["port"], P_GPS, g.get("baud"), g.label, "GPS")
        if t in YAW_GPS_TYPES:
            yaw_gps.append(g)
            if t in (17, 18, 22, 23) and (g.get("pos_x") is None or g.get("pos_y") is None):
                b.errors.append(_("{label}: antenna position X/Y is needed for GPS heading (moving baseline)", label=g.label))
            if t in (25, 26) and g.get("mb_type") != 0:        # one receiver with two antennas: there is no other GPS to measure from
                if g.get("mb_type") is None:
                    b.set(f"GPS{g.n}_MB_TYPE", 1, g.label, _("Both antennas belong to this receiver"))
                if math.hypot(*(g.get(f"mb_ofs_{a}") or 0 for a in "xyz")) < MIN_BASELINE_M:
                    b.errors.append(_("{label}: the position of the main antenna relative to the second one (offset X/Y/Z) is needed for the "
                                      "heading, at least 5 cm; ArduPilot refuses the heading without it", label=g.label))
    # ArduPilot takes the first port with the GPS protocol as receiver 1, and SERIAL3/SERIAL4 have it by default:
    # an empty one in front of the real port would hide the receiver.
    b.gps_ports = sorted(n for g in gpss if g["interface"] == "uart" and (n := b.ports.get(str(g["port"]).upper())))
    roles = sorted(int(g["gps_type"]) for g in gpss)
    if any(t in (17, 18) for t in roles) and roles != [17, 18]:
        b.errors.append(_("u-blox moving baseline: one GPS must be BASE (17), the other ROVER (18)"))
    if any(t in (22, 23) for t in roles) and roles != [22, 23]:
        b.errors.append(_("DroneCAN moving baseline: one GPS must be BASE (22), the other ROVER (23)"))
    elif roles == [22, 23]:
        nodes = [g.get("can_node") for g in gpss]
        if None in nodes:
            b.critical.append(_("DroneCAN moving baseline: enter the node ID of both receivers. Without them ArduPilot numbers the receivers "
                                "itself, base and rover can be swapped and the heading is then wrong by up to 180°"))
        elif nodes[0] == nodes[1]:
            b.errors.append(_("DroneCAN moving baseline: both receivers have the same node ID"))
    auto = [g for g in gpss if g.get("auto_config") is None]
    if auto:
        dc = [g for g in auto if g["interface"] == "dronecan"]       # one parameter for all receivers; 2 includes the serial ones
        b.set("GPS_AUTO_CONFIG", 2 if dc else 1, (dc or auto)[0].label,
              _("Configure the GPS automatically (including DroneCAN)") if dc else _("Configure the GPS automatically (serial)"))
    if any(g.get("compass") for g in gpss):
        b.set("COMPASS_ENABLE", 1, "GPS", _("External compass in the GPS module"))
    if yaw_gps:
        b.set("AHRS_EKF_TYPE", 3, "GPS", _("GPS heading needs EKF3"))
        b.set("EK3_ENABLE", 1, "GPS", _("EKF3 enabled"))
        has_compass = any(g.get("compass") for g in gpss)
        b.set("EK3_SRC1_YAW", 3 if has_compass else 2, "GPS",
              _("Heading source GPS") + (_(" (compass as fallback)") if has_compass else ""))
    if len(gpss) == 2:
        if opts.get("gps_auto_switch", 1) == 2 and roles in ([17, 18], [22, 23]):
            b.critical.append(_("GPS: two units as moving baseline must not be blended (GPS_AUTO_SWITCH 2), the heading becomes unreliable. Choose the better one (1)"))
        b.set("GPS_AUTO_SWITCH", opts.get("gps_auto_switch", 1), _("Options"), _("Switching between two GPS units"))
    if not any(g.get("compass") for g in gpss) and not yaw_gps:
        b.warnings.append(_("No external compass: the built-in compass may suffer from motor/current interference."))


def free_default_gps_ports(b: Builder) -> None:
    """After all devices have their port: switches the GPS default off on empty ports in front of the real one."""
    for n in (3, 4):
        if b.gps_ports and n < b.gps_ports[-1] and n not in b.used_ports:
            b.set(f"SERIAL{n}_PROTOCOL", -1, "GPS", _("Nothing is connected here; the GPS default of this port would hide the receiver on SERIAL{n}",
                                                      n=b.gps_ports[-1]))


def rule_outputs(b: Builder, fc: Part, esc: Part) -> None:
    """After the custom parameters: an output the board does not have does nothing, so its motor or servo stands still."""
    have = fc.get("motor_outputs")
    can_motors = MOTOR_FUNC if esc["protocol"] == "dronecan" else ()          # these get their command over the CAN bus
    used = [int(m[1]) for n, p in b.params.items() if (m := re.fullmatch(r"SERVO(\d+)_FUNCTION", n)) and p.value > 0 and p.value not in can_motors]
    if have and used and max(used) > have:
        b.critical.append(_("Flight controller: it has {have:g} outputs, this build uses output {used} — what is connected there does not move",
                            have=have, used=", ".join(str(n) for n in sorted(used) if n > have)))


RC_SERIAL = {"crsf", "elrs", "ghst", "fport", "srxl2"}


def rule_rc(b: Builder, rc: Part | None) -> None:
    if not rc or rc["protocol"] == "none":
        b.critical.append(_("RC receiver: none — manual recovery and the RC loss failsafe are not possible."))
        return
    proto = rc["protocol"]
    if proto == "elrs_mavlink":
        n = b.serial(rc["port"], P_MAVLINK2, rc.get("baud") or 460, rc.label, _("ELRS MAVLink (RC + telemetry)"))
        if n:
            b.set("RSSI_TYPE", 5, rc.label, _("RSSI from the telemetry radio (RADIO_STATUS)"))
        b.warnings.append(_("RC Receiver: in ELRS MAVLink mode the RC channels arrive over MAVLink; the receiver and "
                            "FC baud rates must match, test the RC failsafe on the ground"))
        return
    if proto in RC_SERIAL:
        n = b.serial(rc["port"], P_RCIN, None, rc.label, _("RC input ({upper})", upper=proto.upper()))
        if proto == "fport" and n:
            b.set(f"SERIAL{n}_OPTIONS", 7, rc.label, _("FPort: RX/TX inverted + half duplex"))
        if proto in ("crsf", "elrs", "ghst") and n:
            b.set("RSSI_TYPE", 3, rc.label, _("RSSI from the receiver protocol"))
            b.set(f"SERIAL{n}_OPTIONS", 0, rc.label, _("CRSF: inversion / half duplex off"))
    elif rc.get("connection") == "uart":
        b.serial(rc["port_rcin"], P_RCIN, None, rc.label, _("RC input ({upper})", upper=proto.upper()))
    if proto == "ppm":
        b.notes.append(_("RC Receiver: a PPM signal can only be read on the RCIN pin, not on a serial port."))
    if proto == "elrs":
        bits = 1 << 9
        if rc.get("elrs_420k"):
            bits |= 1 << 13
        b.set_bits("RC_OPTIONS", bits, rc.label, _("ELRS: suppress the CRSF mode message") + (" + 420 kbaud" if bits & (1 << 13) else ""),
                   RC_OPTIONS_DEFAULT)


def rule_links(b: Builder, tels: list[Part], comp: Part | None) -> None:
    for t in tels:
        n = b.serial(t["port"], t["protocol"], t["baud"], t.label, "MAVLink")
        if n and t.get("rtscts") is not None:
            if f"BRD_SER{n}_RTSCTS" not in versions.metadata(b.version, b.vehicle):
                b.warnings.append(_("{label}: ArduPilot {version} has no flow control setting for SERIAL{n}; not applied", label=t.label, version=b.version, n=n))
                continue
            b.set(f"BRD_SER{n}_RTSCTS", t["rtscts"], t.label, _("Hardware flow control"))
    if comp:
        b.serial(comp["port"], comp["protocol"], comp["baud"], comp.label,
                 "MAVLink2" if int(comp["protocol"]) == 2 else "DDS (ROS 2)")


def rule_rangefinders(b: Builder, rfs: list[Part], fc: Part) -> None:
    wired = [(int(r["rng_type"]), r.get("addr")) for r in rfs if int(r["rng_type"]) in I2C_RANGEFINDERS]
    if len(set(wired)) < len(wired):
        b.warnings.append(_("Distance sensors: two equal ones on I2C have the same address: give one of them another address, or use another bus"))
    for rf in rfs:
        t = int(rf["rng_type"])
        if rf["min_m"] >= rf["max_m"]:
            b.errors.append(_("{label}: the min distance must be smaller than the max", label=rf.label))
        if t == 32:
            b.serial(rf["port"], 32, rf.get("baud"), rf.label, _("Distance sensor (MSP)"))
        elif t in SERIAL_RANGEFINDERS:
            b.serial(rf["port"], P_RANGEFINDER, rf.get("baud"), rf.label, _("Distance sensor"))
        if t in CAN_RANGEFINDERS:
            _require_can(b, fc, rf.get("can_port", 1), rf.label, CAN_RANGEFINDERS[t])
            if CAN_RANGEFINDERS[t] == 14:
                b.set(f"CAN_P{int(rf.get('can_port', 1) or 1)}_BITRATE", RADAR_CAN_BITRATE, rf.label, _("Bit rate of the CAN radar"))


def rule_flow(b: Builder, flow: Part | None, fc: Part, gpss: list[Part] | None = None, nav_flow: bool = False, height: bool = True) -> None:
    if not flow:
        return
    if not gpss or nav_flow:
        src = _("Optical flow") + (_(" (no GPS)") if not gpss else _(" (indoor option)"))
        b.set("EK3_SRC1_POSXY", 0, src, _("No horizontal position source (indoor)"))
        b.set("EK3_SRC1_VELXY", 5, src, _("Horizontal velocity: optical flow"))
        b.set("EK3_SRC1_POSZ", 1, src, _("Vertical position: barometer"))
        b.set("EK3_SRC1_VELZ", 0, src, _("No vertical velocity source"))
        b.set("EK3_SRC1_YAW", 1, src, _("Heading: compass"))
    t = int(flow["flow_type"])
    if t in (4, 8):
        b.serial(flow["port"], P_FLOW, flow.get("baud"), flow.label, _("Optical flow"))
    elif t == 5:
        b.serial(flow["port"], P_MAVLINK2, flow.get("baud"), flow.label, _("Optical flow (MAVLink)"))
    elif t == 7:
        b.serial(flow["port"], 32, flow.get("baud"), flow.label, _("Optical flow (MSP)"))
    elif t == 6:
        _require_can(b, fc, flow.get("can_port", 1), flow.label)
    b.notes.append(_("Optical flow: for calibration FLOW_FXSCALER/FYSCALER are set from the flight log."))
    if gpss and not nav_flow:
        b.notes.append(_("Optical flow: for flight without GPS also set the EK3_SRC parameters."))
    if not height:
        b.warnings.append(_("Optical flow needs the distance to the ground: add a distance sensor that points down. Many flow sensors have one "
                            "built in; it is added as a sensor of its own on the same port"))


GCS_SYSID = 254          # must match SOURCE_SYSTEM in app/vehicle.py


def watched_batteries(comps: dict[str, list[Part]]) -> list[str]:
    """Parameter prefixes of the batteries whose voltage is measured."""
    return ["BATT" if pm.n == 1 else f"BATT{pm.n}" for pm in comps["power_module"] if int(pm["monitor"]) != 0 and pm.n <= max(1, len(comps["battery"]))]


def rule_safety(b: Builder, comps: dict[str, list[Part]], opts: dict) -> None:
    for batt in watched_batteries(comps) if opts.get("failsafes") else ():
        b.set(f"{batt}_FS_LOW_ACT", 2, _("Options"), _("Low battery -> RTL"))
        b.set(f"{batt}_FS_CRT_ACT", 1, _("Options"), _("Critical battery -> Land"))
    if opts.get("failsafes") and any(int(t["protocol"]) in (1, 2) for t in comps["telemetry"]):
        # In the GCS failsafe the vehicle only watches the heartbeat of the station with ID MAV_GCS_SYSID (formerly SYSID_MYGCS).
        # This GCS talks as 254; if the default 255 is kept the vehicle does not notice when this GCS closes.
        b.set("FS_GCS_ENABLE", 1, _("Options"), _("RTL when the telemetry/GCS link is lost"))
        b.set("MAV_GCS_SYSID", GCS_SYSID, _("Options"), _("The GCS failsafe should watch this station ({GCS_SYSID})", GCS_SYSID=GCS_SYSID))
        b.warnings.append(_("GCS failsafe: the vehicle only watches the station with system ID {GCS_SYSID}; if you fly "
                            "with Mission Planner/QGC (255) set MAV_GCS_SYSID to 255.", GCS_SYSID=GCS_SYSID))
    if opts.get("fence"):
        if not comps["gps"]:
            b.warnings.append(_("Geofence: no GPS — the circle/polygon limit does not work, only the max altitude limit "
                                "was enabled"))
            b.set("FENCE_ENABLE", 1, _("Options"), _("Geofence enabled (no GPS)"))
            b.set("FENCE_TYPE", 1, _("Options"), _("Max altitude only (needs no position)"))
            b.set("FENCE_ACTION", 2, _("Options"), _("Land on breach (RTL needs a position)"))
            b.set("FENCE_ALT_MAX", opts["fence_alt_max"], _("Options"), _("Fence max altitude"))
            return
        b.set("FENCE_ENABLE", 1, _("Options"), _("Geofence enabled"))
        b.set("FENCE_TYPE", 7, _("Options"), _("Max altitude + circle + polygon"))
        b.set("FENCE_ACTION", 1, _("Options"), _("RTL on breach (else Land)"))
        b.set("FENCE_ALT_MAX", opts["fence_alt_max"], _("Options"), _("Fence max altitude"))
        b.set("FENCE_RADIUS", opts["fence_radius"], _("Options"), _("Fence radius"))


# =============================================================================
# Entry point
# =============================================================================

def generate(components: dict, options: dict | None = None, version: str | None = None) -> dict:
    """components: {category: [instance, ...] | instance | None}
    Returns: {"version", "params", "errors", "warnings", "notes", "files"}"""
    version = versions.closest_version(version)
    b = Builder(version=version)
    components, derived, label_messages = partspec.apply(components)
    b.derived = derived
    comps: dict[str, list[Part]] = {}
    raws: list[tuple[Part, dict]] = []

    plane = bool(catalog.instances(components.get("vtol_frame")))
    b.vehicle = "plane" if plane else "copter"
    for cat in catalog.load_catalog()["categories"]:
        items = catalog.instances(components.get(cat["id"]))
        if plane and cat["id"] == "frame":        # the QuadPlane airframe replaces the copter frame
            items = []
        if not items and cat["required"] and not (plane and cat["id"] == "frame"):
            b.errors.append(_("Required part missing: {cat}", cat=catalog_text(cat["title"])))
        if len(items) > cat["max_instances"]:
            b.errors.append(_("{cat}: at most {cat2}", cat=catalog_text(cat["title"]), cat2=cat['max_instances']))
            items = items[:cat["max_instances"]]
        parts = []
        for i, raw in enumerate(items, start=1):
            title = catalog_text(cat["title"])
            label = title.split(" (")[0].split(" /")[0] + (f" #{i}" if cat["max_instances"] > 1 and len(items) > 1 else "")
            try:
                values, missing = catalog.normalize(cat["fields"], raw)
            except (ValueError, TypeError) as e:
                b.errors.append(f"{label}: {e}")
                continue
            b.warnings += [f"{label}: {m}" for c, k, m in label_messages if c == cat["id"] and k == i - 1]
            for m in missing:
                b.errors.append(_("{label}: '{m}' is required", label=label, m=m))
            # Fields without data in the template: the default is not used if the user did not enter a value
            pr = catalog.preset(cat["id"], raw.get("_preset")) if raw.get("_preset") else None
            for fid in (pr or {}).get("need_input", []):
                if fid in values and raw.get(fid) in (None, ""):
                    f = next(x for x in cat["fields"] if x["id"] == fid)
                    values[fid] = None
                    needed = f.get("required") or (f["type"] == "select" and f.get("default") is not None)     # the rules cannot work without a choice
                    (b.errors if needed else b.warnings).append(
                        _("{label}: '{f}' is unknown for this part — please enter it", label=label, f=catalog_text(f["label"])))
            part = Part(cat["id"], i, values, label)
            parts.append(part)
            raws.append((part, raw))
        comps[cat["id"]] = parts

    dtype = catalog.drone_type((options or {}).get("drone_type"))
    try:
        opts = catalog.normalize_options(options)
    except (ValueError, TypeError) as e:
        b.errors.append(_("Options: {e}", e=e))
        opts = catalog.normalize_options({})

    if b.errors:
        return _result(b, version)

    one = lambda c: comps[c][0] if comps.get(c) else None   # noqa: E731
    fc, frame, esc, motor, prop = (one(c) for c in ("flight_controller", "frame", "esc", "motor", "propeller"))
    try:
        b.ports = catalog.parse_portmap(fc["ports"])
    except ValueError as e:
        b.errors.append(_("Flight controller: {e}", e=e))
        return _result(b, version)

    if plane:
        frame = Part("vtol_frame", 1, quadplane.rule_airframe(b, one("vtol_frame"), esc), one("vtol_frame").label)
        if b.errors:
            return _result(b, version)
    else:
        rule_frame(b, frame, esc)
        if b.errors:                  # custom frame without a usable motor table
            return _result(b, version)
    rule_esc_motor(b, frame, esc, motor, fc)
    rule_power(b, comps["battery"], comps["power_module"], fc, esc, motor)
    rule_initial_tune(b, prop, motor, esc, opts, None if plane else hover_share(frame, motor),
                      plane and one("vtol_frame").get("transition") == "tilt_front_vectored")
    rule_gps(b, comps["gps"], fc, opts)
    rule_rc(b, one("rc_receiver"))
    rule_links(b, comps["telemetry"], one("companion"))
    rule_rangefinders(b, comps["rangefinder"], fc)
    rule_flow(b, one("optical_flow"), fc, comps["gps"], opts.get("nav_source") == "flow", any(int(r.get("orient", 25)) == 25 for r in comps["rangefinder"]))
    free_default_gps_ports(b)
    (quadplane.rule_safety if plane else rule_safety)(b, comps, opts)
    rule_consistency(b, frame, esc, motor, prop, comps["battery"], None if plane else dtype, comps["power_module"])
    for part, raw in raws:
        pr = catalog.preset(part.cat, raw.get("_preset")) if raw.get("_preset") else None
        if pr and pr.get("verify"):
            b.warnings.append(_("{label}: the data of '{pr}' is not verified — compare with the manufacturer's documentation", label=part.label, pr=catalog_text(pr.get("name", pr["id"]))))

    for part, raw in raws:          # field->parameter and custom parameters after the rules (higher priority)
        apply_field_params(b, part)
        apply_overrides(b, part, raw)
    if plane:
        quadplane.rule_defaults(b)
    rule_outputs(b, fc, esc)
    return _result(b, version)


def _result(b: Builder, version: str) -> dict:
    out = []
    for p in sorted(b.params.values(), key=lambda p: p.name):
        name, value = versions.to_version(p.name, p.value, version)
        value = round(value, 6)
        issues = versions.validate(name, value, version, b.vehicle)
        out.append({
            "name": name, "value": value, "source": p.source, "reason": p.reason,
            "bits": p.bits, "base": p.base, "override": p.prio == PRIO_OVERRIDE,
            "issues": issues, "known": not any(i["level"] == "error" for i in issues),
            **versions.describe(name, version, b.vehicle),
        })
        b.warnings.extend(i["msg"] for i in issues if i["level"] == "error")
    warnings = list(dict.fromkeys(b.warnings))
    critical = list(dict.fromkeys(b.critical))
    alerts = ([{"level": "critical", "blocking": True, "msg": m, "step": _step_of(m)} for m in dict.fromkeys(b.errors)]
              + [{"level": "critical", "blocking": False, "msg": m, "step": _step_of(m)} for m in critical]
              + [{"level": "caution", "blocking": False, "msg": m, "step": _step_of(m)} for m in warnings])
    return {"version": version, "vehicle": b.vehicle, "firmware": versions.FIRMWARE[b.vehicle], "params": out, "errors": b.errors, "warnings": warnings, "critical": critical,
            "alerts": alerts, "notes": list(dict.fromkeys(b.notes)), "files": b.files, "derived": b.derived}


# The wizard step a warning belongs to (from the part name at the start of the message)
_STEP_PREFIX = [
    (N_("Custom frame"), "frame"), (N_("Motors "), "frame"), (N_("Frame"), "frame"), ("QuadPlane", "frame"), (N_("Propeller"), "propeller"),
    ("ESC", "esc"), (N_("Bidirectional DShot"), "esc"), ("Motor", "motor"), (N_("Battery"), "battery"), (N_("Power"), "power_module"), (N_("Measurement"), "power_module"),
    ("GPS", "gps"), (N_("No external compass"), "gps"), ("u-blox", "gps"), (N_("DroneCAN moving"), "gps"), ("RC", "rc_receiver"),
    (N_("Telemetry"), "telemetry"), (N_("Companion"), "companion"), (N_("Distance"), "rangefinder"), (N_("Optical"), "optical_flow"),
    (N_("Flight controller"), "flight_controller"), ("Geofence", "options"), (N_("Options"), "options"), (N_("Drone type"), "type"),
]


def _step_of(msg: str) -> str | None:
    for prefix, step in _STEP_PREFIX:
        if msg.startswith(_(prefix)):
            return step
    for c in catalog.load_catalog()["categories"]:
        if msg.startswith(catalog_text(c["title"]).split(" (")[0].split(" /")[0]):
            return c["id"]
    return None


# =============================================================================
# Consistency between parts
# =============================================================================

FRAME_ARMS = {1: 4, 2: 6, 3: 8, 4: 4, 5: 3, 7: 3, 12: 6, 14: 10}            # frames with equal arms
FRAME_MOTORS = {1: 4, 2: 6, 3: 8, 4: 8, 5: 6, 7: 3, 12: 12, 14: 10}
ASYM_TYPES = {2, 3, 4, 5, 15, 19}                                      # V, H, V/A-tail, I, Y4: the arm spacing is not equal


def _prop_spacing_mm(frame: Part) -> float | None:
    """Shortest distance between the centres of two neighbouring motors (mm)."""
    motors = frame.get("motors") or []
    if int(frame["frame_class"]) == 15 and len(motors) >= 3:
        longest, scale = max(float(m["dist"]) for m in motors), 1.0
        if longest < 25:              # relative arm lengths (1 = normal arm), not mm: the wheelbase gives the size
            if not longest or not frame.get("wheelbase_mm"):
                return None
            scale = frame["wheelbase_mm"] / 2 / longest
        pts = [(scale * float(m["dist"]) * math.cos(math.radians(float(m["angle"]))),
                scale * float(m["dist"]) * math.sin(math.radians(float(m["angle"])))) for m in motors]
        d = [math.dist(a, c) for i, a in enumerate(pts) for c in pts[i + 1:] if math.dist(a, c) > 1]
        return min(d) if d else None
    wb, arms = frame.get("wheelbase_mm"), FRAME_ARMS.get(int(frame["frame_class"]))
    if not wb or not arms or int(frame.get("frame_type") or 1) in ASYM_TYPES:
        return None
    return wb * math.sin(math.pi / arms)        # equally spaced arms on a circle


def rule_consistency(b: Builder, frame: Part | None, esc: Part | None, motor: Part | None,
                     prop: Part | None, bats: list[Part], dtype: dict | None, pms: list[Part] | None = None) -> None:
    if frame and prop and prop.get("diameter_in"):
        dia = prop["diameter_in"] * 25.4
        sp = _prop_spacing_mm(frame)
        if sp:
            if dia > sp:
                b.critical.append(_("Propeller: {prop:g}\" ({dia:.0f} mm) is larger than the {sp:.0f} mm between neighbouring "
                                    "motors — the propellers hit each other", prop=prop['diameter_in'], dia=dia, sp=sp))
            elif dia > sp * 0.93:
                b.warnings.append(_("Propeller: very little clearance between the tips ({dia:.0f} mm); efficiency and "
                                    "vibration may get worse", dia=sp - dia))
        if frame.get("prop_max_in") and prop["diameter_in"] > frame["prop_max_in"] * 1.005:
            b.warnings.append(_("Propeller: {prop:g}\" is larger than the {mx:g}\" the frame is made for", prop=prop["diameter_in"], mx=frame["prop_max_in"]))
    if frame and motor and (share := hover_share(frame, motor)):
        if share > 0.77:
            b.critical.append(_("Motor: thrust is only {x:.1f} times the takeoff weight — the vehicle cannot be controlled safely", x=1 / share))
        elif share > 0.56:
            b.warnings.append(_("Motor: thrust is {x:.1f} times the takeoff weight; at least 2 times is recommended", x=1 / share))
    if esc and motor and esc.get("max_current_a") and motor.get("max_current_a"):
        e, m = esc["max_current_a"], motor["max_current_a"]
        if e < m:
            b.critical.append(_("ESC: {e:g} A continuous, motor peak current {m:g} A — the ESC may burn", e=e, m=m))
        elif e < m * 1.15:
            b.warnings.append(_("ESC: small current margin ({e:g} A / motor {m:g} A); a 15-20% margin is recommended", e=e, m=m))
    if bats and motor and motor.get("max_current_a") and frame:
        bat = bats[0]
        n = len(frame.get("motors") or []) if int(frame["frame_class"]) == 15 else \
            FRAME_MOTORS.get(int(frame["frame_class"]), 0)
        need = n * motor["max_current_a"]
        rated = [pm.get("max_current_a") for pm in (pms or [])[:len(bats)] if int(pm["monitor"]) != 0]      # one per battery: they share the current
        if n and rated and all(rated) and sum(rated) < need:
            (b.critical if sum(rated) < need * 0.6 else b.warnings).append(
                _("Power module: it carries {have:.0f} A, the motors draw ~{need:.0f} A at full throttle — it can overheat and cut the power",
                  have=sum(rated), need=need))
        if bat.get("c_rating") and bat.get("capacity_mah") and n:
            cmax = bat["c_rating"] * bat["capacity_mah"] / 1000
            if cmax < need * 0.6:
                b.critical.append(_("Battery: can supply at most ~{cmax:.0f} A, the motors draw ~{need:.0f} A at full throttle "
                                    "— the voltage collapses", cmax=cmax, need=need))
            elif cmax < need:
                b.warnings.append(_("Battery: {cmax:.0f} A continuous, total motor peak {need:.0f} A — do not hold full "
                                    "throttle for long", cmax=cmax, need=need))
    if motor and motor.get("kv") and bats and bats[0].get("cells") and prop and prop.get("diameter_in"):
        tip = math.pi * prop["diameter_in"] * 0.0254 * motor["kv"] * bats[0]["cells"] * 4.2 / 60          # without load; about 3/4 of it in flight
        if tip > 450:
            b.warnings.append(_("Motor: {kv:g} KV with {cells:g} cells is too fast for a {d:g} inch propeller: its tips would come close to the speed of "
                                "sound. Check the KV, the cell count and the propeller", kv=motor["kv"], cells=bats[0]["cells"], d=prop["diameter_in"]))
    if dtype:
        typ = dtype.get("typical") or {}
        name = catalog_text(dtype.get("name", dtype["id"]))

        def chk(val, key, what):
            rng = typ.get(key)
            if val is None or not isinstance(rng, list) or len(rng) != 2:
                return
            lo, hi = rng
            if not (lo * 0.85 <= val <= hi * 1.15):
                b.warnings.append(_("Drone type: {what} {val:g}, the typical range for '{name}' is {lo:g}-{hi:g}", what=what, val=val, name=name, lo=lo, hi=hi))
        chk(prop.get("diameter_in") if prop else None, "prop_in", _("propeller (in)"))
        chk(frame.get("wheelbase_mm") if frame else None, "wheelbase_mm", _("wheelbase (mm)"))
        chk(bats[0].get("cells") if bats else None, "cells", _("cell count"))
        chk(motor.get("kv") if motor else None, "motor_kv", _("motor KV"))
        chk(frame.get("auw_g") if frame else None, "auw_g", _("takeoff weight (g)"))
