"""QuadPlane (ArduPlane) rules: airframe -> output functions, tilt, tailsitter, failsafes.

The motor, tune and power rules are shared with copters (rules.py): ArduPlane has the same libraries under other prefixes, so
the copter names are translated by plane_param(). Sources: https://ardupilot.org/plane/docs/quadplane-support.html
"""
from __future__ import annotations

from . import catalog
from .i18n import N_, _, catalog_text

LAYOUT = {"quad_x": (1, 1, 4), "quad_plus": (1, 0, 4), "hexa_x": (2, 1, 6), "octa_x": (3, 1, 8), "tri": (7, None, 3)}   # class, type, motors
MOTOR_FUNC = [33, 34, 35, 36, 37, 38, 39, 40]
TRI_FUNC = [33, 34, 36]                        # AP_MotorsTri uses motors 1, 2 and 4
FN_AILERON, FN_ELEVATOR, FN_RUDDER, FN_THROTTLE, FN_TAIL = 4, 19, 21, 70, 39
FN_TILT_FRONT, FN_TILT_REAR, FN_TILT_LEFT, FN_TILT_RIGHT = 41, 45, 75, 76
FN_ELEVON_L, FN_ELEVON_R, FN_VTAIL_L, FN_VTAIL_R = 77, 78, 79, 80
ONLY_ARM_IN_QMODE_OR_AUTO = 1 << 18            # Q_OPTIONS
DEFAULT_OUTPUTS = (1, 2, 3, 4)                 # ArduPlane assigns aileron, elevator, throttle, rudder here by default

RENAMED = {"FRAME_CLASS": "Q_FRAME_CLASS", "FRAME_TYPE": "Q_FRAME_TYPE", "RC_SPEED": "Q_RC_SPEED", "FS_GCS_ENABLE": "FS_GCS_ENABL",
           "FS_THR_VALUE": "THR_FS_VALUE", "MOT_SAFE_DISARM": None, "ACRO_Y_RATE": None, "FS_OPTIONS": None}


def plane_param(name: str, value: float) -> tuple[str | None, float]:
    """Copter name -> ArduPlane name. None: there is no equivalent."""
    if name == "FS_THR_ENABLE":
        return "THR_FAILSAFE", float(bool(value))       # copter: which action; plane: on/off (the action is FS_LONG_ACTN)
    if name in RENAMED:
        return RENAMED[name], value
    for old, new in (("MOT_", "Q_M_"), ("ATC_", "Q_A_")):
        if name.startswith(old):
            return new + name[len(old):], value
    return name, value


# The choices in the catalog have the numbers of ArduCopter. ArduPlane numbers the same actions differently (its 3 is "Terminate":
# motors off in the air), see Plane::Failsafe_Action in ArduPlane/Plane.h and handle_battery_failsafe() in events.cpp (4.5-4.7).
# ArduCopter number -> (ArduPlane number, name, is it what the user chose?)
BATT_ACTION = {0: (0, N_("None"), True), 1: (4, "QLAND", True), 2: (1, "RTL", True), 3: (1, "RTL", False), 4: (1, "RTL", False), 5: (3, N_("Terminate"), True),
               6: (2, N_("DO_LAND_START landing, else RTL"), True), 7: (4, "QLAND", False)}


def failsafe_choice(b, part, field: dict, name: str, value: int) -> bool:
    """Writes a failsafe action chosen for ArduCopter with the numbers of ArduPlane. False: not a failsafe action."""
    from .rules import PRIO_FIELD
    label = catalog_text(field["label"])
    if name == "FS_OPTIONS":
        if value:
            b.warnings.append(_("{label}: '{field}' does not exist on ArduPlane; not applied", label=part.label, field=label))
        return True
    battery = name.endswith(("_FS_LOW_ACT", "_FS_CRT_ACT"))
    if not battery and name not in ("FS_GCS_ENABLE", "FS_THR_ENABLE"):
        return False
    choice = next((catalog_text(str(o["label"])) for o in field["options"] if o["value"] == value), str(value))
    if battery:
        number, action, exact = BATT_ACTION[value]
        action = _(action)
        b.set(name, number, part.label, f"{label}: {action}", PRIO_FIELD)
    else:                                         # on/off; what happens is FS_LONG_ACTN, one value for RC and GCS loss
        exact, action = value in (0, 1), "RTL"
        b.set(name, float(bool(value)), part.label, f"{label}: {action if value else _('None')}", PRIO_FIELD)
        if value:
            b.set("FS_LONG_ACTN", 1, part.label, _("RC or GCS lost for a long time -> RTL (in a VTOL mode: QLAND)"), PRIO_FIELD)
    if not exact:
        b.warnings.append(_("{label}: '{field}' = \"{choice}\" does not exist on ArduPlane; {action} is used", label=part.label, field=label, choice=choice, action=action))
    return True


def initial_yaw_acceleration(d: float) -> float:
    """Q_A_ACC_Y_MAX in deg/s/s by propeller diameter: 75 (6"), 67.5 (10"), 45 (20"), 22.5 (30").
    https://ardupilot.org/plane/docs/quadplane-vtol-tuning-process.html"""
    pts = [(6, 75.0), (10, 67.5), (20, 45.0), (30, 22.5)]
    if d <= 6:
        return 75.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if d <= x1:
            return round(y0 + (y1 - y0) * (d - x0) / (x1 - x0), 1)
    return 22.5


def rule_airframe(b, air, esc) -> dict:
    """Sets the airframe parameters. Returns the values of the lift frame for the shared motor rules."""
    src = "QuadPlane"
    layout, how, surf = air["lift_layout"], air["transition"], air["surfaces"]
    cls, typ, n = LAYOUT[layout]
    tri = layout == "tri"
    try:
        given = catalog.parse_motor_list(air.get("lift_outputs", ""))
    except ValueError as e:
        b.errors.append(f"QuadPlane: {e}")
        given = []
    outs = given or ([5, 6, 8] if tri else [5 + i for i in range(n)])
    if len(outs) != n:
        b.errors.append(_("QuadPlane: {n} lift motor outputs are needed, {given} given", n=n, given=len(outs)))

    used: list[tuple[int, int, str]] = [(o, f, _("lift motor {i}", i=f - 32)) for o, f in zip(outs, TRI_FUNC if tri else MOTOR_FUNC)]

    def out(field: str, func: int, what: str) -> None:
        o = air.get(field)
        if o is None:
            b.errors.append(_("QuadPlane: the output for '{what}' is missing", what=what))
        else:
            used.append((int(o), func, what))

    if surf in ("standard", "aileron_elevator", "vtail"):
        out("out_1", FN_AILERON, _("aileron"))
    if surf in ("standard", "aileron_elevator"):
        out("out_2", FN_ELEVATOR, _("elevator"))
    if surf == "standard":
        out("out_4", FN_RUDDER, _("rudder"))
    if surf == "vtail":
        out("out_2", FN_VTAIL_L, _("left V-tail"))
        out("out_4", FN_VTAIL_R, _("right V-tail"))
    if surf == "elevon":
        out("out_1", FN_ELEVON_L, _("left elevon"))
        out("out_2", FN_ELEVON_R, _("right elevon"))
    if how == "separate":
        out("out_3", FN_THROTTLE, _("forward motor"))
    if tri and how not in ("tilt_front_vectored", "tailsitter"):
        out("out_tail", FN_TAIL, _("tail yaw servo"))

    b.set("Q_ENABLE", 1, src, _("QuadPlane support on"))
    b.set("Q_FRAME_CLASS", cls, src, _("Lift motor layout"))
    if typ is not None:
        b.set("Q_FRAME_TYPE", typ, src, _("Lift motor layout"))

    if how.startswith("tilt"):
        if how != "tilt_all" and layout not in ("quad_x", "tri"):
            b.errors.append(_("QuadPlane: tilting front motors are supported for Quad X and tricopter layouts"))
        mask = sum(1 << (f - 33) for _o, f, _w in used[:n]) if how == "tilt_all" else (3 if tri else 5)     # quad X: 1 front right, 3 front left
        b.set("Q_TILT_ENABLE", 1, src, _("Tilting motors"))
        b.set("Q_TILT_MASK", mask, src, _("Which motors tilt (bit 0 = motor 1)"))
        b.set("Q_TILT_TYPE", 2 if how == "tilt_front_vectored" else 0, src, _("Tilt servo type"))
        if how == "tilt_front_vectored":
            out("out_tilt_1", FN_TILT_LEFT, _("left tilt servo"))
            out("out_tilt_2", FN_TILT_RIGHT, _("right tilt servo"))
        else:
            out("out_tilt_1", FN_TILT_FRONT, _("front tilt servo"))
            if how == "tilt_all":
                out("out_tilt_2", FN_TILT_REAR, _("rear tilt servo"))
    elif how == "tailsitter":
        if tri:
            b.errors.append(_("QuadPlane: a tricopter layout cannot be a tailsitter here"))
        # 2 keeps the lift motors stabilising in forward flight and forbids arming there: only for aircraft without control surfaces.
        b.set("Q_TAILSIT_ENABLE", 2 if surf == "none" else 1, src, _("Tailsitter: the lift motors also fly forward"))
        if surf == "none":                 # ArduPlane sets this bit itself at every start; without it the comparison never agrees
            air.values["q_options"] = int(air.get("q_options") or 0) | ONLY_ARM_IN_QMODE_OR_AUTO
    if surf == "none" and how != "tailsitter":
        b.critical.append(_("QuadPlane: no control surfaces — forward flight cannot be controlled"))

    taken: dict[int, str] = {}
    for o, func, what in used:
        if not 1 <= o <= 16:
            b.errors.append(_("QuadPlane: output {o} is not between 1 and 16", o=o))
        elif o in taken:
            b.errors.append(_("QuadPlane: output {o} is used by both '{a}' and '{b}'", o=o, a=taken[o], b=what))
        else:
            taken[o] = what
            b.set(f"SERVO{o}_FUNCTION", func, src, _("Output {out} -> {what}", out=o, what=what))
    for o in DEFAULT_OUTPUTS:
        if o not in taken:
            b.set(f"SERVO{o}_FUNCTION", 0, src, _("Output {o} is not used (clears the ArduPlane default)", o=o))
    if air.get("rtl_mode") is not None and int(air["rtl_mode"]) == 0:
        b.warnings.append(_("QuadPlane: after RTL the aircraft circles over home and does not land; choose \"Fly home, then land vertically\" "
                            "if it should"))
    b.notes.append(_("QuadPlane: check the direction of every control surface, tilt servo and motor on the ground, without propellers, in "
                     "FBWA and QSTABILIZE."))
    b.notes.append(_("QuadPlane: enter the stall and cruise speeds (AIRSPEED_MIN, AIRSPEED_CRUISE) of your aircraft."))
    return {"frame_class": cls, "frame_type": 1 if typ is None else typ, "outputs": outs, "auw_g": air.get("auw_g")}


def rule_defaults(b) -> None:
    """End points of the lift ESCs, if neither the ESC nor the motor asked for other values."""
    for name, v in (("Q_M_PWM_MIN", 1000), ("Q_M_PWM_MAX", 2000)):
        if name not in b.params and any(k == "Q_M_PWM_TYPE" for k in b.params):
            b.set(name, v, "ESC", _("Standard servo pulse range"))


def rule_safety(b, comps: dict, opts: dict) -> None:
    from .rules import GCS_SYSID, watched_batteries
    src = _("Options")
    for batt in watched_batteries(comps) if opts.get("failsafes") else ():
        b.set(f"{batt}_FS_LOW_ACT", 1, src, _("Low battery -> RTL"))            # the numbers differ from ArduCopter
        b.set(f"{batt}_FS_CRT_ACT", 4, src, _("Critical battery -> QLAND (vertical landing on the spot)"))
    if opts.get("failsafes") and any(int(t["protocol"]) in (1, 2) for t in comps["telemetry"]):          # MAVLink
        b.set("FS_GCS_ENABL", 1, src, _("Failsafe when the telemetry/GCS link is lost"))
        b.set("FS_LONG_ACTN", 1, src, _("RC or GCS lost for a long time -> RTL (in a VTOL mode: QLAND)"))
        b.set("MAV_GCS_SYSID", GCS_SYSID, src, _("The GCS failsafe should watch this station ({GCS_SYSID})", GCS_SYSID=GCS_SYSID))
        b.warnings.append(_("GCS failsafe: the vehicle only watches the station with system ID {GCS_SYSID}; if you fly "
                            "with Mission Planner/QGC (255) set MAV_GCS_SYSID to 255.", GCS_SYSID=GCS_SYSID))
    if opts.get("fence"):
        gps = bool(comps["gps"])
        b.set("FENCE_ENABLE", 1, src, _("Geofence enabled"))
        b.set("FENCE_TYPE", 7 if gps else 1, src, _("Max altitude + circle + polygon") if gps else _("Max altitude only (needs no position)"))
        b.set("FENCE_ACTION", 1, src, _("RTL on breach"))
        b.set("FENCE_ALT_MAX", opts["fence_alt_max"], src, _("Fence max altitude"))
        if gps:
            b.set("FENCE_RADIUS", opts["fence_radius"], src, _("Fence radius"))
            if opts["fence_radius"] < 300:
                b.warnings.append(_("Geofence: a radius of {r:g} m is small for forward flight; an aircraft needs room to turn", r=opts["fence_radius"]))
