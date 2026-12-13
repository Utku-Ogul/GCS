"""Kural motoru (v2): parça özellikleri -> ArduCopter parametreleri.

Bir parametrenin değeri üç kaynaktan gelebilir, öncelik sırası:
    3  kullanıcının parçaya yazdığı özel parametre (overrides)
    2  parametreye doğrudan bağlı alan (şemada `param:`)
    1  türetilmiş kural (bu dosyadaki rule_* fonksiyonları)
Yüksek öncelik düşüğü ezer (not düşülür); aynı öncelikte farklı değer = çakışma hatası.

İsimler kanoniktir (4.7); hedef sürüme çeviri versions.py'de yapılır.
Başlangıç ayarı formülleri Mission Planner "Initial Parameters" hesaplayıcısının matematiğidir.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import catalog, versions

PRIO_RULE, PRIO_FIELD, PRIO_OVERRIDE = 1, 2, 3

MOTOR_COUNT = {1: 4, 2: 6, 3: 8, 4: 8, 5: 6, 7: 3, 12: 12, 14: 10}
MOT_PWM_TYPE = {"pwm": 0, "oneshot125": 2, "dshot150": 4, "dshot300": 5, "dshot600": 6}
DSHOT = {"dshot150", "dshot300", "dshot600"}
CHEMISTRY = {"lipo": (4.2, 3.3), "lipohv": (4.35, 3.3), "liion": (4.1, 2.8)}

SERIAL_RANGEFINDERS = {20, 19, 27, 8, 11, 37, 35}
CAN_RANGEFINDERS = {24, 33, 34}
RC_OPTIONS_DEFAULT = 32          # ArduPilot varsayılanı: bit5
YAW_GPS_TYPES = {17, 18, 22, 23, 25, 26}   # yön (heading) veren GPS rolleri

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
    warnings: list[str] = field(default_factory=list)     # "dikkat" seviyesi
    critical: list[str] = field(default_factory=list)     # "kritik" ama çıktıyı engellemeyen
    notes: list[str] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    used_ports: dict[int, str] = field(default_factory=dict)
    part_serial: dict[str, int] = field(default_factory=dict)
    can_ports: dict[int, int] = field(default_factory=dict)     # CAN portu -> protokol
    can_drivers: dict[int, int] = field(default_factory=dict)   # protokol -> sürücü no   # parça etiketi -> SERIALn
    ports: dict[str, int] = field(default_factory=dict)

    def set(self, name: str, value, source: str, reason: str, prio: int = PRIO_RULE) -> None:
        value = float(value)
        old = self.params.get(name)
        if old:
            same = math.isclose(old.value, value, rel_tol=1e-6, abs_tol=1e-9)
            if prio < old.prio:
                return
            if prio > old.prio:
                if not same:
                    self.notes.append(f"{name}: '{source}' değeri ({value:g}) '{old.source}' önerisini ({old.value:g}) ezdi")
            elif not same and old.bits is None:
                self.errors.append(
                    f"Çakışma: {name} için '{old.source}' {old.value:g}, '{source}' {value:g} istiyor")
                return
        self.params[name] = Param(name, value, source, reason, prio)

    def set_bits(self, name: str, bits: int, source: str, reason: str, base: int) -> None:
        old = self.params.get(name)
        if old and old.bits is not None:
            old.bits |= bits
            old.value = float(int(old.base) | old.bits)
            old.reason += f"; {reason}"
            return
        if old:   # kullanıcı açıkça değer vermiş
            return
        self.params[name] = Param(name, float(base | bits), source, reason, bits=bits, base=base)

    def uart(self, port_label: str, source: str) -> int | None:
        if not port_label:
            self.errors.append(f"{source}: seri port seçin")
            return None
        n = self.ports.get(port_label.upper())
        if n is None:
            self.errors.append(f"{source}: '{port_label}' portu uçuş kontrolcüsünde tanımlı değil "
                               f"(mevcut: {', '.join(self.ports) or '-'})")
            return None
        if n in self.used_ports:
            self.errors.append(f"{source}: {port_label} (SERIAL{n}) zaten '{self.used_ports[n]}' tarafından kullanılıyor")
            return None
        self.used_ports[n] = source
        self.part_serial.setdefault(source, n)
        return n

    def serial(self, port_label: str, protocol: int, baud, source: str, what: str) -> int | None:
        n0 = self.ports.get((port_label or "").upper())
        cur = self.params.get(f"SERIAL{n0}_PROTOCOL") if n0 else None
        if n0 in self.used_ports and cur is not None and int(cur.value) == protocol and protocol in SHAREABLE_PROTOCOLS:
            self.part_serial.setdefault(source, n0)
            return n0                       # aynı protokol (MSP/MAVLink) tek portu paylaşabilir
        n = self.uart(port_label, source)
        if n:
            self.set(f"SERIAL{n}_PROTOCOL", protocol, source, f"{port_label} -> {what}")
            if baud is not None:
                self.set(f"SERIAL{n}_BAUD", baud, source, f"{what} baud")
        return n


@dataclass
class Part:
    """Bir kategorinin bir örneği (ör. 2. GPS)."""
    cat: str
    n: int                 # 1'den başlar
    values: dict
    label: str             # "GPS #2" veya "GPS"

    def __getitem__(self, k):
        return self.values[k]

    def get(self, k, d=None):
        v = self.values.get(k, d)
        return d if v is None else v


# =============================================================================
# Genel: alan -> parametre ve özel parametreler
# =============================================================================

def apply_field_params(b: Builder, part: Part) -> None:
    for f in catalog.visible_fields(part.cat, part.values):
        pname = f.get("param")
        value = part.values.get(f["id"])
        if not pname or value is None or isinstance(value, (list, str)):
            continue
        if "{s}" in pname and part.label not in b.part_serial:
            b.warnings.append(f"{part.label}: '{f['label']}' seri porta bağlı ama port atanamadı; uygulanmadı")
            continue
        name = pname.format(n=part.n, b="" if part.n == 1 else str(part.n), s=b.part_serial.get(part.label, 0))
        b.set(name, float(value) * f.get("scale", 1), part.label, f["label"], PRIO_FIELD)


def apply_overrides(b: Builder, part: Part, raw: dict) -> None:
    values, errors = catalog.parse_overrides(raw.get("_overrides", ""))
    b.errors += [f"{part.label}: {e}" for e in errors]
    for name, v in values.items():
        b.set(name, v, f"{part.label} (özel)", "Kullanıcı tanımlı parametre", PRIO_OVERRIDE)


CAN_PROTO_NAME = {1: "DroneCAN", 7: "Ainstein USD1", 11: "Benewake"}


def _require_can(b: Builder, fc: Part, port: int, source: str, protocol: int = 1) -> int | None:
    """CAN portunu bir sürücüye bağlar; aynı protokol aynı sürücüyü paylaşır. Dönüş: sürücü no (CAN_Dn)."""
    port = int(port or 1)
    if int(fc.get("can_ports", 0)) < port:
        b.errors.append(f"{source}: CAN{port} istiyor ama uçuş kontrolcüsünde {int(fc.get('can_ports', 0))} CAN portu var")
        return None
    prev = b.can_ports.get(port)
    if prev is not None and prev != protocol:
        b.errors.append(f"{source}: CAN{port} zaten {CAN_PROTO_NAME.get(prev, prev)} için kullanılıyor; "
                        f"{CAN_PROTO_NAME.get(protocol, protocol)} başka bir CAN portuna bağlanmalı")
        return None
    b.can_ports[port] = protocol
    drv = b.can_drivers.setdefault(protocol, len(b.can_drivers) + 1)
    name = CAN_PROTO_NAME.get(protocol, str(protocol))
    b.set(f"CAN_P{port}_DRIVER", drv, source, f"CAN{port} portu -> {drv}. sürücü ({name})")
    b.set(f"CAN_D{drv}_PROTOCOL", protocol, source, f"CAN sürücüsü {drv}: {name}")
    return drv


# =============================================================================
# Gövde / motorlar
# =============================================================================

def motor_count(frame: Part) -> int:
    if int(frame["frame_class"]) == 15:
        return len(frame.get("motors", []))
    return MOTOR_COUNT.get(int(frame["frame_class"]), 4)


SHAREABLE_PROTOCOLS = {32, 1, 2}     # MSP, MAVLink1/2: birden çok cihaz/akış aynı portta olabilir


def motor_functions(frame: Part) -> list[tuple[int, int, str]]:
    """[(çıkış, SERVOn_FUNCTION, açıklama)] — gövdenin bütün motor (ve tricopter kuyruk servosu) çıkışları."""
    start = int(frame.get("motor_output_start", 1))
    if int(frame["frame_class"]) == 7:      # AP_MotorsTri: motor 1, 2, 4 + kuyruk servosu kanal 7
        return [(start, 33, "Motor1"), (start + 1, 34, "Motor2"), (start + 3, 36, "Motor4"),
                (start + 6, 39, "Kuyruk yaw servosu (Motor7 fonksiyonu)")]
    return [(out, MOTOR_FUNC[i], f"Motor{i + 1}") for i, out in enumerate(motor_outputs(frame))]


def motor_outputs(frame: Part) -> list[int]:
    start = int(frame.get("motor_output_start", 1))
    return [start + i for i in range(motor_count(frame))]


def custom_frame_lua(frame: Part) -> str:
    """Özel gövde için ArduPilot Scripting Matrix betiği.

    Katsayılar AP_MotorsMatrix::add_motor() ile aynı:  roll = cos(açı+90°) = -sin(açı),
    pitch = cos(açı); yaw: CCW = +1, CW = -1 (AP_MOTORS_MATRIX_YAW_FACTOR_*).
    Mesafe katsayısı roll/pitch'i ölçekler; ArduPilot init() sırasında normalize eder.
    """
    motors = frame["motors"]
    lines = [
        "-- GCS Parça Yapılandırıcı tarafından üretildi: özel motor matrisi",
        f"-- Gövde: {frame.get('custom_name', 'ozel')}   motor sayısı: {len(motors)}",
        "-- Konum: SD kart APM/scripts/  |  FRAME_CLASS=15, SCR_ENABLE=1, sonra yeniden başlatın",
        "-- add_motor_raw(motor_no(0..), roll, pitch, yaw, test_sırası)",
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
    name = str(frame.get("custom_name", "ozel")).replace('"', "'")
    lines += ["", f'assert(MotorsMatrix:init({len(motors)}), "MotorsMatrix başlatılamadı")',
              f'motors:set_frame_string("{name}")', ""]
    return "\n".join(lines)


def rule_frame(b: Builder, frame: Part, esc: Part) -> None:
    cls = int(frame["frame_class"])
    if cls == 15:
        motors = frame.get("motors", [])
        if len(motors) < 3:
            b.errors.append("Özel gövde: en az 3 motor tanımlayın")
            return
        if len(motors) > len(MOTOR_FUNC):
            b.errors.append(f"Özel gövde: en fazla {len(MOTOR_FUNC)} motor")
            return
        b.set("SCR_ENABLE", 1, "Gövde", "Özel motor matrisi Lua betiğiyle tanımlanır")
        b.files.append({"name": "APM/scripts/gcs_frame.lua", "content": custom_frame_lua(frame),
                        "help": "SD karttaki APM/scripts/ klasörüne kopyalayın (yoksa oluşturun)."})
        cw = sum(m["dir"] == "cw" for m in motors)
        if cw != len(motors) - cw:
            b.warnings.append(f"Özel gövde: {cw} CW / {len(motors) - cw} CCW motor — yaw tork dengesi bozuk olabilir")
        b.notes.append("Özel gövde: betiği SD karta kopyalayıp yeniden başlatın, sonra Motor Test ile "
                       "her motorun yerini ve yönünü doğrulayın.")
    start = int(frame.get("motor_output_start", 1))
    if esc["protocol"] != "dronecan":
        for out, func, what in motor_functions(frame):
            b.set(f"SERVO{out}_FUNCTION", func, "Gövde", f"Çıkış {out} -> {what}")
    if start != 1 and esc["protocol"] != "dronecan":
        b.warnings.append(f"Motorlar {start}. çıkıştan başlıyor: 1-{start - 1} arası çıkışlarda eski motor "
                          "fonksiyonları kalmışsa SERVOn_FUNCTION=0 yapın.")


def rule_esc_motor(b: Builder, frame: Part, esc: Part, motor: Part, fc: Part) -> None:
    proto = esc["protocol"]
    outs = motor_outputs(frame)
    mask = sum(1 << (o - 1) for o in outs)
    if proto == "dronecan":
        drv = _require_can(b, fc, esc.get("can_port", 1), "ESC") or 1
        b.set(f"CAN_D{drv}_UC_ESC_BM", (1 << len(outs)) - 1, "ESC", f"DroneCAN ESC 1-{len(outs)}")
        if esc.get("hobbywing_can"):
            b.set_bits(f"CAN_D{drv}_UC_OPTION", 1 << 7, "ESC", "Hobbywing DroneCAN ESC desteği", 0)
        b.notes.append("DroneCAN ESC: ESC düğüm numaraları / ESC indeksleri motor sırasına göre ayarlanmalı.")
        _rpm_notch(b, "DroneCAN ESC durum mesajı (RPM)")
        return

    b.set("MOT_PWM_TYPE", MOT_PWM_TYPE[proto], "ESC", f"ESC protokolü {proto}")
    if proto not in DSHOT:
        if esc.get("pwm_min"):
            b.set("MOT_PWM_MIN", esc["pwm_min"], "ESC", "ESC alt sınırı")
        if esc.get("pwm_max"):
            b.set("MOT_PWM_MAX", esc["pwm_max"], "ESC", "ESC üst sınırı")
        b.notes.append("PWM ESC'ler için ESC kalibrasyonu yapılmalı.")
        return

    edt = bool(esc.get("edt"))
    b.set("SERVO_DSHOT_ESC", {"blheli32": 3 if edt else 1, "blheli_s": 4 if edt else 2}[esc["firmware"]],
          "ESC", f"ESC yazılımı {esc['firmware']}{' + EDT' if edt else ''}")
    if fc.get("iomcu"):
        if max(outs) <= 8:
            b.set("BRD_IO_DSHOT", 1, "Uçuş kontrolcüsü", "MAIN çıkışlarda (IO işlemcisi) DShot")
    reversed_ = catalog.parse_motor_list(esc.get("reversed", ""))
    if reversed_:
        bad = [m for m in reversed_ if not 1 <= m <= len(outs)]
        if bad:
            b.errors.append(f"ESC: ters motor numarası geçersiz {bad} (1-{len(outs)})")
        else:
            b.set("SERVO_BLH_RVMASK", sum(1 << (outs[m - 1] - 1) for m in reversed_), "ESC",
                  f"DShot ile ters dönen motorlar: {', '.join(map(str, reversed_))}")

    rpm = False
    if esc.get("bidir"):
        b.set("SERVO_BLH_BDMASK", mask, "ESC", f"Çıkış {outs[0]}-{outs[-1]} çift yönlü DShot")
        rpm = True
        if fc.get("iomcu") and max(outs) <= 8:
            b.warnings.append("Çift yönlü DShot IO işlemcili MAIN çıkışlarda her kartta desteklenmez; "
                              "kart notlarını kontrol edin (gerekirse motorları AUX'a alın ve 'İlk motor çıkışı'nı değiştirin).")
    if esc.get("serial_telem"):
        b.serial(esc.get("telem_port"), P_ESC_TELEM, None, "ESC", "ESC telemetrisi")
        b.set("SERVO_BLH_AUTO", 1, "ESC", "Motor çıkışlarında BLHeli telemetri/passthrough")
        b.set("SERVO_BLH_TRATE", 10, "ESC", "ESC telemetri istek hızı (Hz, 0 = kapalı)")
        rpm = True
    if rpm:
        if motor.get("poles") is None:
            b.errors.append("Motor: RPM telemetrisi için mıknatıs kutup sayısı girilmeli (mıknatısları sayın)")
            return
        b.set("SERVO_BLH_POLES", motor["poles"], "Motor", "RPM hesabı için kutup sayısı")
        _rpm_notch(b, "ESC telemetrisi")


def _rpm_notch(b: Builder, what: str) -> None:
    b.set("INS_HNTCH_ENABLE", 1, "ESC", f"RPM ({what}) ile harmonik notch filtresi")
    b.set("INS_HNTCH_MODE", 3, "ESC", "Notch frekans kaynağı: ESC telemetrisi")
    b.set("INS_HNTCH_REF", 1, "ESC", "ESC telemetri modunda referans ölçek")
    b.set("INS_HNTCH_OPTS", 2, "ESC", "Multi-Source: her motor için ayrı notch")
    b.notes.append("Notch frekansı (INS_HNTCH_FREQ/BW) ilk uçuş logundaki FFT'ye göre ayarlanmalı.")


# =============================================================================
# Güç
# =============================================================================

def battery_cell_volts(bat: Part) -> tuple[float, float]:
    vmax, vmin = CHEMISTRY[bat["chemistry"]]
    return bat.get("cell_max_v", vmax), bat.get("cell_min_v", vmin)


def rule_power(b: Builder, bats: list[Part], pms: list[Part], fc: Part, esc: Part, motor: Part) -> None:
    if len(pms) < len(bats):
        b.warnings.append(f"{len(bats)} batarya var ama {len(pms)} ölçüm modülü: fazlası izlenmeyecek")
    for pm in pms:
        p = "BATT" if pm.n == 1 else f"BATT{pm.n}"
        monitor = int(pm["monitor"])
        b.set(f"{p}_MONITOR", monitor, pm.label, "Batarya ölçüm tipi")
        if monitor in (3, 4):
            if pm.get("use_board_sensor"):
                vm, ap = fc.get("board_volt_mult"), fc.get("board_amp_pervlt")
                if vm is None:
                    b.warnings.append(f"{pm.label}: uçuş kontrolcüsünün dahili sensör katsayısı bilinmiyor; kart varsayılanı kalır")
                else:
                    b.set(f"{p}_VOLT_MULT", vm, "Uçuş kontrolcüsü", "Dahili gerilim sensörü katsayısı")
                if monitor == 4 and ap is not None:
                    b.set(f"{p}_AMP_PERVLT", ap, "Uçuş kontrolcüsü", "Dahili akım sensörü katsayısı")
            else:
                if pm.get("volt_mult") is None:
                    b.warnings.append(f"{pm.label}: gerilim katsayısı (VOLT_MULT) bilinmiyor — kart varsayılanı kalır")
                else:
                    b.set(f"{p}_VOLT_MULT", pm["volt_mult"], pm.label, "Gerilim bölücü katsayısı")
                if monitor == 4 and pm.get("amp_per_volt") is None:
                    b.warnings.append(f"{pm.label}: akım sensörü katsayısı (AMP_PERVLT) bilinmiyor — kart/ESC varsayılanı "
                                      "kalır; akım ölçümünü pens ampermetreyle kalibre edin")
                elif monitor == 4:
                    b.set(f"{p}_AMP_PERVLT", pm["amp_per_volt"], pm.label, "Akım sensörü katsayısı")
                    if pm.get("amp_offset") is not None:
                        b.set(f"{p}_AMP_OFFSET", pm["amp_offset"], pm.label, "Akım sensörü sıfır ofseti")
            pins = [("volt_pin", "VOLT_PIN"), ("curr_pin", "CURR_PIN")]
            for fid, suffix in pins:
                v = pm.get(fid)
                if v is None and pm.n == 1:
                    v = fc.get(f"batt_{fid}")
                if v is not None and (suffix == "VOLT_PIN" or monitor == 4):
                    b.set(f"{p}_{suffix}", v, pm.label, "Analog giriş pini")
            if pm.n > 1 and (pm.get("volt_pin") is None):
                b.errors.append(f"{pm.label}: ikinci analog modül için gerilim pini girilmeli")
            if pm.get("needs_calibration"):
                b.warnings.append(f"{pm.label}: VOLT_MULT / AMP_PERVLT multimetre ve akım ölçümüyle kalibre edilmeli.")
        elif monitor == 8:
            _require_can(b, fc, pm.get("can_port", 1), pm.label)
        elif monitor == 9 and not (esc.get("bidir") or esc.get("serial_telem")):
            b.errors.append(f"{pm.label}: ESC telemetrisi ölçümü seçili ama ESC telemetrisi yok")
        if pm.get("max_cells") and bats and pm.n <= len(bats) and bats[pm.n - 1].get("cells", 0) > pm["max_cells"]:
            b.errors.append(f"{pm.label}: modül en fazla {pm['max_cells']:g}S, batarya {bats[pm.n - 1]['cells']:g}S")

    for bat in bats:
        p = "BATT" if bat.n == 1 else f"BATT{bat.n}"
        if bat.n > len(pms) or int(pms[bat.n - 1]["monitor"]) == 0:
            if bat.n == 1:
                b.critical.append("Batarya: ölçüm modülü yok — batarya failsafe'i çalışmaz, batarya biterken araç düşer.")
            continue
        cells = int(bat["cells"])
        vmax, vmin = battery_cell_volts(bat)
        src = f"{bat.label} {cells}S {bat['chemistry']}"
        b.set(f"{p}_CAPACITY", bat["capacity_mah"], src, "Batarya kapasitesi")
        b.set(f"{p}_ARM_VOLT", round((cells - 1) * 0.1 + (vmin + 0.3) * cells, 2), src, "Kalkış için asgari gerilim")
        b.set(f"{p}_LOW_VOLT", round((vmin + 0.3) * cells, 2), src, f"Düşük: hücre başı {vmin + 0.3:.2f} V")
        b.set(f"{p}_CRT_VOLT", round((vmin + 0.2) * cells, 2), src, f"Kritik: hücre başı {vmin + 0.2:.2f} V")
        if bat.n == 1:
            b.set("MOT_BAT_VOLT_MAX", round(vmax * cells, 2), src, f"{cells} × {vmax} V (tam dolu)")
            b.set("MOT_BAT_VOLT_MIN", round(vmin * cells, 2), src, f"{cells} × {vmin} V (boş)")
            for part in (esc, motor):
                mx = part.get("cells_max")
                if mx and cells > mx:
                    b.errors.append(f"{part.label}: en fazla {mx:g}S destekliyor, batarya {cells}S")
            mn = motor.get("cells_min")
            if mn and cells < mn:
                b.warnings.append(f"Motor için önerilen en az {mn:g}S, batarya {cells}S")


# =============================================================================
# Başlangıç ayarı
# =============================================================================

def _round_to_100(v: float) -> float:
    return math.floor((v + 50) / 100) * 100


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
    """Pervane çapına (inç) göre başlangıç değerleri — ArduPilot wiki "Setting up for Tuning" tablosu:
    INS_GYRO_FILTER 80/40/20 Hz (5/10/20"), ATC_ACC_P/R_MAX 1100/500/200 (10/20/30"), ATC_ACC_Y_MAX: Mission Planner formülü max(80, 360 - 9·d) (4.7 wiki 10"=270; eski tablo 200/100/90),
    MOT_THST_EXPO 0.55/0.65/0.75 (5/10/20"+, 0.75 üstü önerilmez). Tablo noktaları arası doğrusal ara değer;
    10"'tan küçükte P/R için Mission Planner yardımcı formülü (en fazla 1800), yaw için aynı eğimle uzatma.
    Dönüş: (acc_p, acc_y [deg/s/s], gyro [Hz], expo)"""
    if d >= 10:
        acc_p = _interp(d, [(10, 1100), (20, 500), (30, 200)])
    else:
        mp = (-2.613267 * d ** 3 + 343.39216 * d ** 2 - 15083.7121 * d + 235771) / 100
        acc_p = min(1800.0, mp * 1100 / 1166.6)      # MP eğrisi, 10"'ta wiki değerine bağlanır
    acc_y = max(80.0, -9.0 * d + 360.0)               # MP formülü; 4.7 wiki 10" = 270
    gyro = max(20.0, min(100.0, 400.0 / d))           # 5"=80, 10"=40, 20"=20; küçük pervanede üst sınır 100 Hz
    expo = max(0.2, min(0.75, 0.65 + 0.1 * math.log2(d / 10)))
    return round(acc_p, -1), round(acc_y), float(round(gyro)), round(expo, 2)


def rule_initial_tune(b: Builder, prop: Part, motor: Part, esc: Part, opts: dict) -> None:
    if not opts.get("initial_tune"):
        return
    d = float(prop["diameter_in"])
    src = f'Pervane {d:g}"'
    acc_p, acc_y, gyro, expo = initial_tune_values(d)
    flt = max(10.0, gyro / 2)

    b.set("ATC_ACC_P_MAX", acc_p, src, "Pitch ivme limiti (wiki: 10\"=1100, 20\"=500, 30\"=200)")
    b.set("ATC_ACC_R_MAX", acc_p, src, "Roll ivme limiti (wiki tablosu)")
    b.set("ATC_ACC_Y_MAX", acc_y, src, "Yaw ivme limiti (MP formülü 360 - 9·çap)")
    b.set("ACRO_Y_RATE", round(0.5 * acc_y * 100 / 4500 * 45, 1), src, "Acro yaw hızı (ACRO_YAW_P × 45)")
    b.set("INS_GYRO_FILTER", gyro, src, "Gyro alçak geçiren filtre")
    b.set("INS_ACCEL_FILTER", 10, src, "İvmeölçer filtresi")
    for axis in ("PIT", "RLL"):
        b.set(f"ATC_RAT_{axis}_FLTD", flt, src, "D filtresi = gyro filtresi / 2")
        b.set(f"ATC_RAT_{axis}_FLTT", flt, src, "Hedef filtresi = gyro filtresi / 2")
        b.set(f"ATC_RAT_{axis}_FLTE", 0, src, "Hata filtresi kapalı")
    b.set("ATC_RAT_YAW_FLTD", 0, src, "Yaw D filtresi kapalı")
    b.set("ATC_RAT_YAW_FLTT", flt, src, "Yaw hedef filtresi")
    b.set("ATC_RAT_YAW_FLTE", 2, src, "Yaw hata filtresi")
    b.set("ATC_THR_MIX_MAN", 0.1, src, "İlk uçuş için; sonra 0.5")
    b.set("MOT_THST_HOVER", 0.2, src, "Başlangıç değeri; uçuşta öğrenilir")
    if motor.get("tmotor_curve"):
        b.set("MOT_THST_EXPO", 0.2, "Motor", "T-Motor itki eğrisi")
        if esc["protocol"] in ("pwm", "oneshot125"):
            b.set("MOT_PWM_MIN", 1100, "Motor", "T-Motor önerisi")
            b.set("MOT_PWM_MAX", 1940, "Motor", "T-Motor önerisi")
    else:
        b.set("MOT_THST_EXPO", expo, src, "İtki eğrisi (wiki: 5\"=0.55, 10\"=0.65, 20\"+=0.75)")
    b.notes.append("İlk test uçuşundan sonra ATC_THR_MIX_MAN=0.5 yapın ve AutoTune çalıştırın.")


# =============================================================================
# Sensörler ve bağlantılar
# =============================================================================

def rule_gps(b: Builder, gpss: list[Part], fc: Part, opts: dict) -> None:
    if not gpss:
        b.warnings.append("GPS yok: Loiter/RTL/Auto modları kullanılamaz.")
        return
    yaw_gps = []
    for g in gpss:
        iface, t = g["interface"], int(g["gps_type"])
        if iface == "dronecan":
            if t not in (9, 22, 23):
                b.errors.append(f"{g.label}: DroneCAN bağlantısında tip DroneCAN / DroneCAN Moving Baseline olmalı")
            _require_can(b, fc, g.get("can_port", 1), g.label)
        elif t in (9, 22, 23):
            b.errors.append(f"{g.label}: DroneCAN tipi seçili ama bağlantı DroneCAN değil")
        if iface == "uart":
            b.serial(g["port"], P_GPS, g.get("baud"), g.label, "GPS")
        if t in YAW_GPS_TYPES:
            yaw_gps.append(g)
            if t in (17, 18, 22, 23) and (g.get("pos_x") is None or g.get("pos_y") is None):
                b.errors.append(f"{g.label}: GPS ile yön (moving baseline) için anten konumu X/Y girilmeli")
    roles = sorted(int(g["gps_type"]) for g in gpss)
    if any(t in (17, 18) for t in roles) and roles != [17, 18]:
        b.errors.append("u-blox moving baseline: bir GPS BASE (17), diğeri ROVER (18) olmalı")
    if any(t in (22, 23) for t in roles) and roles != [22, 23]:
        b.errors.append("DroneCAN moving baseline: bir GPS BASE (22), diğeri ROVER (23) olmalı")
    for g in gpss:
        if g.get("auto_config") is None:
            dc = g["interface"] == "dronecan"
            b.set("GPS_AUTO_CONFIG", 2 if dc else 1, g.label,
                  "GPS'i otomatik yapılandır (DroneCAN dahil)" if dc else "GPS'i otomatik yapılandır (seri)")
    if any(g.get("compass") for g in gpss):
        b.set("COMPASS_ENABLE", 1, "GPS", "GPS modülündeki harici pusula")
    if yaw_gps:
        b.set("AHRS_EKF_TYPE", 3, "GPS", "GPS ile yön EKF3 gerektirir")
        b.set("EK3_ENABLE", 1, "GPS", "EKF3 açık")
        has_compass = any(g.get("compass") for g in gpss)
        b.set("EK3_SRC1_YAW", 3 if has_compass else 2, "GPS",
              "Yön kaynağı GPS" + (" (pusula yedek)" if has_compass else ""))
    if len(gpss) == 2:
        b.set("GPS_AUTO_SWITCH", opts.get("gps_auto_switch", 1), "Seçenekler", "İki GPS arasında geçiş")
    if not any(g.get("compass") for g in gpss) and not yaw_gps:
        b.warnings.append("Harici pusula yok: dahili pusula motor/akım parazitinden etkilenebilir.")


RC_SERIAL = {"crsf", "elrs", "ghst", "fport", "srxl2"}


def rule_rc(b: Builder, rc: Part | None) -> None:
    if not rc or rc["protocol"] == "none":
        b.critical.append("RC alıcı: yok — elle kurtarma ve RC kaybı failsafe'i mümkün değil.")
        return
    proto = rc["protocol"]
    if proto == "elrs_mavlink":
        n = b.serial(rc["port"], P_MAVLINK2, rc.get("baud") or 460, rc.label, "ELRS MAVLink (RC + telemetri)")
        if n:
            b.set("RSSI_TYPE", 5, rc.label, "RSSI telemetri radyosundan (RADIO_STATUS)")
        b.warnings.append("RC Alıcı: ELRS MAVLink modunda RC kanalları MAVLink üzerinden gelir; "
                          "alıcı ve FC baud hızı aynı olmalı, RC failsafe'ini yerde test edin")
        return
    if proto in RC_SERIAL:
        n = b.serial(rc["port"], P_RCIN, None, rc.label, f"RC girişi ({proto.upper()})")
        if proto == "fport" and n:
            b.set(f"SERIAL{n}_OPTIONS", 7, rc.label, "FPort: RX/TX ters + yarı çift yönlü")
        if proto in ("crsf", "elrs", "ghst") and n:
            b.set("RSSI_TYPE", 3, rc.label, "RSSI alıcı protokolünden")
            b.set(f"SERIAL{n}_OPTIONS", 0, rc.label, "CRSF: ters çevirme / yarı çift yön kapalı")
    elif rc.get("connection") == "uart":
        b.serial(rc["port_rcin"], P_RCIN, None, rc.label, f"RC girişi ({proto.upper()})")
    if proto == "elrs":
        bits = 1 << 9
        if rc.get("elrs_420k"):
            bits |= 1 << 13
        b.set_bits("RC_OPTIONS", bits, rc.label, "ELRS: CRSF mod mesajını bastır" + (" + 420 kbaud" if bits & (1 << 13) else ""),
                   RC_OPTIONS_DEFAULT)


def rule_links(b: Builder, tels: list[Part], comp: Part | None) -> None:
    for t in tels:
        n = b.serial(t["port"], t["protocol"], t["baud"], t.label, "MAVLink")
        if n and t.get("rtscts") is not None:
            if n > 8:
                continue
            b.set(f"BRD_SER{n}_RTSCTS", t["rtscts"], t.label, "Donanım akış kontrolü")
    if comp:
        b.serial(comp["port"], comp["protocol"], comp["baud"], comp.label,
                 "MAVLink2" if int(comp["protocol"]) == 2 else "DDS (ROS 2)")


def rule_rangefinders(b: Builder, rfs: list[Part], fc: Part) -> None:
    for rf in rfs:
        t = int(rf["rng_type"])
        if rf["min_m"] >= rf["max_m"]:
            b.errors.append(f"{rf.label}: min mesafe max'tan küçük olmalı")
        if t == 32:
            b.serial(rf["port"], 32, rf.get("baud"), rf.label, "Mesafe sensörü (MSP)")
        elif t in SERIAL_RANGEFINDERS:
            b.serial(rf["port"], P_RANGEFINDER, rf.get("baud"), rf.label, "Mesafe sensörü")
        if t in CAN_RANGEFINDERS:
            _require_can(b, fc, rf.get("can_port", 1), rf.label, {33: 7, 34: 11}.get(t, 1))


def rule_flow(b: Builder, flow: Part | None, fc: Part, gpss: list[Part] | None = None, nav_flow: bool = False) -> None:
    if not flow:
        return
    if not gpss or nav_flow:
        src = "Optik akış" + (" (GPS yok)" if not gpss else " (iç mekan seçeneği)")
        b.set("EK3_SRC1_POSXY", 0, src, "Yatay konum kaynağı yok (iç mekan)")
        b.set("EK3_SRC1_VELXY", 5, src, "Yatay hız: optik akış")
        b.set("EK3_SRC1_POSZ", 1, src, "Dikey konum: barometre")
        b.set("EK3_SRC1_VELZ", 0, src, "Dikey hız kaynağı yok")
        b.set("EK3_SRC1_YAW", 1, src, "Yön: pusula")
    t = int(flow["flow_type"])
    if t in (4, 8):
        b.serial(flow["port"], P_FLOW, flow.get("baud"), flow.label, "Optik akış")
    elif t == 5:
        b.serial(flow["port"], P_MAVLINK2, flow.get("baud"), flow.label, "Optik akış (MAVLink)")
    elif t == 7:
        b.serial(flow["port"], 32, flow.get("baud"), flow.label, "Optik akış (MSP)")
    elif t == 6:
        _require_can(b, fc, flow.get("can_port", 1), flow.label)
    b.notes.append("Optik akış: kalibrasyon için FLOW_FXSCALER/FYSCALER uçuş logundan ayarlanır; "
                   "GPS'siz uçuş için EK3_SRC ayarlarını ayrıca yapın.")


GCS_SYSID = 254          # app/vehicle.py SOURCE_SYSTEM ile aynı olmalı


def rule_safety(b: Builder, comps: dict[str, list[Part]], opts: dict) -> None:
    if opts.get("failsafes") and comps["power_module"] and int(comps["power_module"][0]["monitor"]) != 0:
        b.set("BATT_FS_LOW_ACT", 2, "Seçenekler", "Düşük batarya -> RTL")
        b.set("BATT_FS_CRT_ACT", 1, "Seçenekler", "Kritik batarya -> Land")
    if opts.get("failsafes") and comps["telemetry"]:
        # Araç GCS failsafe'inde yalnız MAV_GCS_SYSID (eski SYSID_MYGCS) kimlikli istasyonun heartbeat'ini izler.
        # Bu GCS 254 ile konuşur; varsayılan 255 kalırsa bu GCS kapanınca araç bunu fark etmez.
        b.set("FS_GCS_ENABLE", 1, "Seçenekler", "Telemetri/GCS bağlantısı kesilince RTL")
        b.set("MAV_GCS_SYSID", GCS_SYSID, "Seçenekler", f"GCS failsafe bu istasyonu ({GCS_SYSID}) izlesin")
        b.warnings.append(f"GCS failsafe: araç yalnız sistem kimliği {GCS_SYSID} olan istasyonu izler; "
                          "Mission Planner/QGC (255) ile uçacaksanız MAV_GCS_SYSID'i 255 yapın.")
    if opts.get("fence"):
        if not comps["gps"]:
            b.warnings.append("Geofence: GPS yok — daire/poligon sınırı çalışmaz, yalnız max irtifa sınırı açıldı")
            b.set("FENCE_ENABLE", 1, "Seçenekler", "Geofence açık (GPS yok)")
            b.set("FENCE_TYPE", 1, "Seçenekler", "Yalnız max irtifa (konum gerektirmez)")
            b.set("FENCE_ACTION", 2, "Seçenekler", "İhlalde Land (RTL konum ister)")
            b.set("FENCE_ALT_MAX", opts["fence_alt_max"], "Seçenekler", "Fence max irtifa")
            return
        b.set("FENCE_ENABLE", 1, "Seçenekler", "Geofence açık")
        b.set("FENCE_TYPE", 7, "Seçenekler", "Max irtifa + daire + poligon")
        b.set("FENCE_ACTION", 1, "Seçenekler", "İhlalde RTL (olmazsa Land)")
        b.set("FENCE_ALT_MAX", opts["fence_alt_max"], "Seçenekler", "Fence max irtifa")
        b.set("FENCE_RADIUS", opts["fence_radius"], "Seçenekler", "Fence yarıçapı")


# =============================================================================
# Giriş noktası
# =============================================================================

def generate(components: dict, options: dict | None = None, version: str | None = None) -> dict:
    """components: {kategori: [örnek, ...] | örnek | None}
    Dönüş: {"version", "params", "errors", "warnings", "notes", "files"}"""
    version = versions.closest_version(version)
    b = Builder()
    comps: dict[str, list[Part]] = {}
    raws: list[tuple[Part, dict]] = []

    for cat in catalog.load_catalog()["categories"]:
        items = catalog.instances(components.get(cat["id"]))
        if not items and cat["required"]:
            b.errors.append(f"Zorunlu parça eksik: {cat['title']}")
        if len(items) > cat["max_instances"]:
            b.errors.append(f"{cat['title']}: en fazla {cat['max_instances']} adet")
            items = items[:cat["max_instances"]]
        parts = []
        for i, raw in enumerate(items, start=1):
            label = cat["title"].split(" (")[0].split(" /")[0] + (f" #{i}" if cat["max_instances"] > 1 and len(items) > 1 else "")
            try:
                values, missing = catalog.normalize(cat["fields"], raw)
            except (ValueError, TypeError) as e:
                b.errors.append(f"{label}: {e}")
                continue
            for m in missing:
                b.errors.append(f"{label}: '{m}' girilmeli")
            # Şablonda verisi bulunamayan alanlar: kullanıcı girmediyse varsayılan kullanılmaz
            pr = catalog.preset(cat["id"], raw.get("_preset")) if raw.get("_preset") else None
            for fid in (pr or {}).get("need_input", []):
                if fid in values and raw.get(fid) in (None, ""):
                    f = next(x for x in cat["fields"] if x["id"] == fid)
                    values[fid] = None
                    (b.errors if f.get("required") else b.warnings).append(
                        f"{label}: '{f['label']}' bu parça için bilinmiyor — lütfen girin")
            part = Part(cat["id"], i, values, label)
            parts.append(part)
            raws.append((part, raw))
        comps[cat["id"]] = parts

    dtype = catalog.drone_type((options or {}).get("drone_type"))
    try:
        opts = catalog.normalize_options(options)
    except (ValueError, TypeError) as e:
        b.errors.append(f"Seçenekler: {e}")
        opts = catalog.normalize_options({})

    if b.errors:
        return _result(b, version)

    one = lambda c: comps[c][0] if comps.get(c) else None   # noqa: E731
    fc, frame, esc, motor, prop = (one(c) for c in ("flight_controller", "frame", "esc", "motor", "propeller"))
    try:
        b.ports = catalog.parse_portmap(fc["ports"])
    except ValueError as e:
        b.errors.append(f"Uçuş kontrolcüsü: {e}")
        return _result(b, version)

    rule_frame(b, frame, esc)
    rule_esc_motor(b, frame, esc, motor, fc)
    rule_power(b, comps["battery"], comps["power_module"], fc, esc, motor)
    rule_initial_tune(b, prop, motor, esc, opts)
    rule_gps(b, comps["gps"], fc, opts)
    rule_rc(b, one("rc_receiver"))
    rule_links(b, comps["telemetry"], one("companion"))
    rule_rangefinders(b, comps["rangefinder"], fc)
    rule_flow(b, one("optical_flow"), fc, comps["gps"], opts.get("nav_source") == "flow")
    rule_safety(b, comps, opts)
    rule_consistency(b, frame, esc, motor, prop, comps["battery"], dtype)
    for part, raw in raws:
        pr = catalog.preset(part.cat, raw.get("_preset")) if raw.get("_preset") else None
        if pr and pr.get("verify"):
            b.warnings.append(f"{part.label}: '{pr.get('name', pr['id'])}' verisi doğrulanmadı — üretici belgesiyle karşılaştırın")

    for part, raw in raws:          # alan->parametre ve özel parametreler kurallardan sonra (öncelikli)
        apply_field_params(b, part)
        apply_overrides(b, part, raw)
    return _result(b, version)


def _result(b: Builder, version: str) -> dict:
    out = []
    for p in sorted(b.params.values(), key=lambda p: p.name):
        name, value = versions.to_version(p.name, p.value, version)
        value = round(value, 6)
        issues = versions.validate(name, value, version)
        out.append({
            "name": name, "value": value, "source": p.source, "reason": p.reason,
            "bits": p.bits, "base": p.base, "override": p.prio == PRIO_OVERRIDE,
            "issues": issues, "known": not any(i["level"] == "error" for i in issues),
            **versions.describe(name, version),
        })
        b.warnings.extend(i["msg"] for i in issues if i["level"] == "error")
    warnings = list(dict.fromkeys(b.warnings))
    critical = list(dict.fromkeys(b.critical))
    alerts = ([{"level": "critical", "blocking": True, "msg": m, "step": _step_of(m)} for m in dict.fromkeys(b.errors)]
              + [{"level": "critical", "blocking": False, "msg": m, "step": _step_of(m)} for m in critical]
              + [{"level": "caution", "blocking": False, "msg": m, "step": _step_of(m)} for m in warnings])
    return {"version": version, "params": out, "errors": b.errors, "warnings": warnings, "critical": critical,
            "alerts": alerts, "notes": list(dict.fromkeys(b.notes)), "files": b.files}


# Uyarının ait olduğu sihirbaz adımı (mesajın başındaki parça adına göre)
_STEP_PREFIX = [
    ("Özel gövde", "frame"), ("Motorlar ", "frame"), ("Gövde", "frame"), ("Pervane", "propeller"),
    ("ESC", "esc"), ("Çift yönlü DShot", "esc"), ("Motor", "motor"), ("Batarya", "battery"), ("Güç", "power_module"), ("Ölçüm", "power_module"),
    ("GPS", "gps"), ("Harici pusula", "gps"), ("u-blox", "gps"), ("DroneCAN moving", "gps"), ("RC", "rc_receiver"),
    ("Telemetri", "telemetry"), ("Yardımcı", "companion"), ("Mesafe", "rangefinder"), ("Optik", "optical_flow"),
    ("Uçuş kontrolcüsü", "flight_controller"), ("Geofence", "options"), ("Seçenekler", "options"), ("Drone tipi", "type"),
]


def _step_of(msg: str) -> str | None:
    for prefix, step in _STEP_PREFIX:
        if msg.startswith(prefix):
            return step
    for c in catalog.load_catalog()["categories"]:
        if msg.startswith(c["title"].split(" (")[0].split(" /")[0]):
            return c["id"]
    return None


# =============================================================================
# Parçalar arası tutarlılık
# =============================================================================

FRAME_ARMS = {1: 4, 2: 6, 3: 8, 4: 4, 5: 3, 7: 3, 12: 6, 14: 10}            # eşit kollu gövdeler
FRAME_MOTORS = {1: 4, 2: 6, 3: 8, 4: 8, 5: 6, 7: 3, 12: 12, 14: 10}
ASYM_TYPES = {2, 3, 4, 5, 15, 19}                                      # V, H, V/A-tail, I, Y4: kol aralığı eşit değil


def _prop_spacing_mm(frame: Part) -> float | None:
    """Komşu iki motor merkezi arası en kısa mesafe (mm)."""
    motors = frame.get("motors") or []
    if int(frame["frame_class"]) == 15 and len(motors) >= 3:
        pts = [(float(m["dist"]) * math.cos(math.radians(float(m["angle"]))),
                float(m["dist"]) * math.sin(math.radians(float(m["angle"])))) for m in motors]
        d = [math.dist(a, c) for i, a in enumerate(pts) for c in pts[i + 1:] if math.dist(a, c) > 1]
        return min(d) if d else None
    wb, arms = frame.get("wheelbase_mm"), FRAME_ARMS.get(int(frame["frame_class"]))
    if not wb or not arms or int(frame.get("frame_type") or 1) in ASYM_TYPES:
        return None
    return wb * math.sin(math.pi / arms)        # çember üzerinde eşit kollar


def rule_consistency(b: Builder, frame: Part | None, esc: Part | None, motor: Part | None,
                     prop: Part | None, bats: list[Part], dtype: dict | None) -> None:
    if frame and prop and prop.get("diameter_in"):
        dia = prop["diameter_in"] * 25.4
        sp = _prop_spacing_mm(frame)
        if sp:
            if dia > sp:
                b.critical.append(f"Pervane: {prop['diameter_in']:g}\" ({dia:.0f} mm) komşu motorlar arası {sp:.0f} mm'den "
                                  "büyük — pervaneler birbirine çarpar")
            elif dia > sp * 0.93:
                b.warnings.append(f"Pervane: uçlar arası boşluk çok az ({sp - dia:.0f} mm); verim ve titreşim kötüleşebilir")
    if esc and motor and esc.get("max_current_a") and motor.get("max_current_a"):
        e, m = esc["max_current_a"], motor["max_current_a"]
        if e < m:
            b.critical.append(f"ESC: sürekli {e:g} A, motor tepe akımı {m:g} A — ESC yanabilir")
        elif e < m * 1.15:
            b.warnings.append(f"ESC: akım payı az ({e:g} A / motor {m:g} A); %15-20 pay önerilir")
    if bats and motor and motor.get("max_current_a") and frame:
        bat = bats[0]
        n = len(frame.get("motors") or []) if int(frame["frame_class"]) == 15 else \
            FRAME_MOTORS.get(int(frame["frame_class"]), 0)
        if bat.get("c_rating") and bat.get("capacity_mah") and n:
            cmax = bat["c_rating"] * bat["capacity_mah"] / 1000
            need = n * motor["max_current_a"]
            if cmax < need * 0.6:
                b.critical.append(f"Batarya: en fazla ~{cmax:.0f} A verebilir, motorlar tam gazda ~{need:.0f} A çeker — "
                                  "gerilim çöker")
            elif cmax < need:
                b.warnings.append(f"Batarya: sürekli {cmax:.0f} A, motorların tepe toplamı {need:.0f} A — tam gazı uzun tutmayın")
    if dtype:
        typ = dtype.get("typical") or {}
        name = dtype.get("name", dtype["id"])

        def chk(val, key, what):
            rng = typ.get(key)
            if val is None or not isinstance(rng, list) or len(rng) != 2:
                return
            lo, hi = rng
            if not (lo * 0.85 <= val <= hi * 1.15):
                b.warnings.append(f"Drone tipi: {what} {val:g}, '{name}' için tipik aralık {lo:g}-{hi:g}")
        chk(prop.get("diameter_in") if prop else None, "prop_in", "pervane (inç)")
        chk(frame.get("wheelbase_mm") if frame else None, "wheelbase_mm", "dingil mesafesi (mm)")
        chk(bats[0].get("cells") if bats else None, "cells", "hücre sayısı")
        chk(motor.get("kv") if motor else None, "motor_kv", "motor KV")
        chk(frame.get("auw_g") if frame else None, "auw_g", "kalkış ağırlığı (g)")
