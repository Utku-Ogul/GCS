"""MAVLink üzerinden araç bağlantısı: parametre okuma, doğrulamalı yazma, yeniden başlatma.

Bağlantı adresi örnekleri (pymavlink formatı):
    udpin:0.0.0.0:14551        SITL / mavlink-router çıkışı (QGC 14550'yi kullanırken)
    tcp:127.0.0.1:5762         SITL ikinci seri port
    /dev/ttyACM0               USB (baud ayrıca verilir)
"""
from __future__ import annotations

import json
import os
import secrets
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402

from . import paramfile, versions  # noqa: E402

_CTRL = {i: " " for i in range(32)} | {127: " "}


def clean_text(t) -> str:
    """Araçtan gelen metin: NUL dolgusunu at, kontrol karakterlerini (satır sonu dahil) boşluk yap."""
    if isinstance(t, (bytes, bytearray)):
        t = bytes(t).decode("utf-8", "replace")
    return str(t).rstrip("\x00").translate(_CTRL).strip()


# MAVLink2 imzalama anahtarları: proje dışında, yalnız sahibine okunur dosyada (araç sysid -> 32 bayt hex)
SIGNING_FILE = Path(os.environ.get("GCS_SIGNING_FILE",
                                   Path.home() / ".config" / "gcs-configurator" / "signing_keys.json"))
UNSIGNED_OK = {mavutil.mavlink.MAVLINK_MSG_ID_RADIO_STATUS}   # SiK telemetri radyosu kendi paketini imzalayamaz


def load_signing_keys() -> dict[str, str]:
    try:
        return json.loads(SIGNING_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_signing_keys(keys: dict[str, str]) -> None:
    SIGNING_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = SIGNING_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keys, f)
    os.replace(tmp, SIGNING_FILE)


def signing_timestamp() -> int:
    """MAVLink imza zaman damgası: 1 Ocak 2015'ten beri 10 µs birimi."""
    return int((max(time.time(), 1420070400) - 1420070400) * 100_000)


def packet_signed(msg) -> bool:
    """Anahtarsız da çalışır: MAVLink2 başlığındaki 'imzalı' bayrağı."""
    buf = getattr(msg, "_msgbuf", None)
    return bool(getattr(msg, "_signed", False)) or bool(buf and len(buf) > 2 and buf[0] == 0xFD and buf[2] & 0x01)


SOURCE_SYSTEM = 254          # QGC 255 kullanır; çakışmasın
SOURCE_COMPONENT = 190       # MAV_COMP_ID_MISSIONPLANNER
BACKUP_DIR = Path(__file__).resolve().parent.parent / "backups"

# Önce yazılırsa alt parametreleri görünür hale getiren "anahtar" parametreler
ENABLERS = ("BATT_MONITOR", "CAN_P1_DRIVER", "CAN_D1_PROTOCOL", "INS_HNTCH_ENABLE",
            "RNGFND1_TYPE", "GPS1_TYPE", "GPS_TYPE", "FENCE_ENABLE", "FRAME_CLASS")


def _f32(v: float) -> float:
    return struct.unpack("f", struct.pack("f", float(v)))[0]


def same_value(a: float, b: float) -> bool:
    return abs(_f32(a) - _f32(b)) <= max(1e-6, abs(_f32(b)) * 1e-6)


class VehicleError(RuntimeError):
    pass


@dataclass
class WriteJob:
    id: str
    total: int
    state: str = "running"          # running | done | failed
    phase: str = "başlıyor"
    done: int = 0
    results: list[dict] = field(default_factory=list)
    backup: str | None = None
    reboot_needed: bool = False
    error: str | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Vehicle:
    def __init__(self) -> None:
        self.conn = None
        self.url: str | None = None
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._cv = threading.Condition()
        self._op_lock = threading.Lock()      # aynı anda tek param işlemi
        self.reset_state()
        self.jobs: dict[str, WriteJob] = {}
        self.hooks: list = []
        self.always_heartbeat = False         # operatörsüz betik/test kullanımı için (varsayılan kapalı)

    # ------------------------------------------------------------------ durum
    def reset_state(self) -> None:
        self.target_system = 0
        self.target_component = 0
        self.last_heartbeat = 0.0
        self.armed = False
        self.vehicle_type = None
        self.fw_version: str | None = None
        self.params: dict[str, float] = {}
        self.param_types: dict[str, int] = {}
        self.param_indexes: set[int] = set()
        self.param_count = 0
        self.params_loading = False
        self.param_seq: dict[str, int] = {}
        self._seq = 0
        self.statustext: list[str] = []
        self.other_gcs: dict[int, float] = {}      # bağlantıda görülen başka GCS'ler (sysid -> son görülme)
        self.signing_active = False                  # giden paketleri imzalıyor ve imzasızı reddediyoruz
        self.vehicle_signed = False                  # aracın son heartbeat'i imzalı mıydı
        self.signing_key_stored = False

    @property
    def connected(self) -> bool:
        return self.conn is not None and time.monotonic() - self.last_heartbeat < 5

    def link_age(self) -> float | None:
        """Araçtan son heartbeat'ten bu yana geçen süre (monotonik saat; sistem saati atlamalarından etkilenmez)."""
        return None if not self.last_heartbeat else round(time.monotonic() - self.last_heartbeat, 2)

    def other_gcs_ids(self) -> list[int]:
        now = time.monotonic()
        return sorted(k for k, t in self.other_gcs.items() if now - t < 10)

    def status(self) -> dict:
        return {
            "url": self.url,
            "link_open": self.conn is not None,
            "connected": self.connected,
            "armed": self.armed,
            "system_id": self.target_system,
            "firmware": self.fw_version,
            "metadata_version": versions.closest_version(self.fw_version) if self.fw_version else None,
            "param_count": self.param_count,
            "params_received": len(self.params),
            "params_loading": self.params_loading,
            "messages": self.statustext[-15:],
            "signing": self.signing_status(),
        }

    # ------------------------------------------------------------- MAVLink2 imzalama
    def signing_status(self) -> dict:
        sig = getattr(getattr(self.conn, "mav", None), "signing", None)
        return {
            "key_stored": self.signing_key_stored,
            "active": self.signing_active,
            "vehicle_signed": self.vehicle_signed,
            "rejected": getattr(sig, "reject_count", 0) if self.signing_active else 0,
            "bad_signatures": getattr(sig, "badsig_count", 0) if self.signing_active else 0,
        }

    def _allow_unsigned(self, mav, msg_id: int) -> bool:
        return msg_id in UNSIGNED_OK

    def _apply_signing(self) -> None:
        """Bu araç için kayıtlı anahtar varsa: giden paketleri imzala, gelen imzasız paketleri reddet."""
        key = load_signing_keys().get(str(self.target_system))
        self.signing_key_stored = bool(key)
        if key and self.conn:
            self.conn.setup_signing(bytes.fromhex(key), sign_outgoing=True,
                                    allow_unsigned_callback=self._allow_unsigned,
                                    initial_timestamp=signing_timestamp())
            self.signing_active = True

    def enable_signing(self, timeout: float = 6.0) -> None:
        """Yeni anahtar üret, araca SETUP_SIGNING ile gönder, yerelde etkinleştir, araçtan imzalı paket gelince doğrula.
        ArduPilot anahtarı yalnız güvenli kanaldan (USB / zaten imzalı bağlantı) kabul eder."""
        if not self.connected:
            raise VehicleError("Araç bağlı değil")
        if self.armed:
            raise VehicleError("Araç ARM durumda: imzalama yalnız yerde ayarlanır")
        if not hasattr(self.conn, "setup_signing"):
            raise VehicleError("Bu bağlantı türü MAVLink2 imzalamayı desteklemiyor")
        key = secrets.token_bytes(32)
        ts = signing_timestamp()
        self.conn.mav.setup_signing_send(self.target_system, self.target_component, key, ts)
        keys = load_signing_keys()
        old = keys.get(str(self.target_system))
        keys[str(self.target_system)] = key.hex()
        save_signing_keys(keys)
        self.signing_key_stored = True
        self.conn.setup_signing(key, sign_outgoing=True, allow_unsigned_callback=self._allow_unsigned,
                                initial_timestamp=ts + 1)
        self.signing_active = True
        with self._cv:
            self.vehicle_signed = False
        if not self._wait(lambda: self.vehicle_signed and self.conn.mav.signing.goodsig_count > 0, timeout):
            # araç anahtarı almadı: geri al ki kendimizi kilitlemeyelim
            if old:
                keys[str(self.target_system)] = old
            else:
                keys.pop(str(self.target_system), None)
            save_signing_keys(keys)
            self.conn.disable_signing()
            self.signing_active = False
            self.signing_key_stored = bool(old)
            if old:
                self._apply_signing()
            raise VehicleError("Araç imzalı paket göndermedi — anahtarı kabul etmedi. İlk kurulumu USB ile yapın.")

    def disable_signing(self, timeout: float = 6.0) -> None:
        """Araçtaki anahtarı sıfırla (tamamı sıfır anahtar = imzalama kapalı), sonra yerel anahtarı sil."""
        if not self.connected:
            raise VehicleError("Araç bağlı değil")
        if self.armed:
            raise VehicleError("Araç ARM durumda: imzalama yalnız yerde değiştirilir")
        if not hasattr(self.conn, "setup_signing"):
            raise VehicleError("Bu bağlantı türü MAVLink2 imzalamayı desteklemiyor")
        sig = self.conn.mav.signing
        sig.allow_unsigned_callback = lambda mav, msg_id: True    # araç imzayı bırakınca bağlantı kopmasın
        self.conn.mav.setup_signing_send(self.target_system, self.target_component, bytes(32), 0)   # imzalı gider
        ok = self._wait(lambda: not self.vehicle_signed, timeout)
        if not ok:
            sig.allow_unsigned_callback = self._allow_unsigned
            raise VehicleError("Araç imzalamayı kapatmadı — anahtar yerelde korunuyor")
        self.conn.disable_signing()
        self.signing_active = False
        keys = load_signing_keys()
        keys.pop(str(self.target_system), None)
        save_signing_keys(keys)
        self.signing_key_stored = False

    # ------------------------------------------------------------- bağlantı
    def connect(self, url: str, baud: int = 115200, timeout: float = 10.0) -> None:
        self.disconnect()
        self.reset_state()
        self.url = url
        self.conn = mavutil.mavlink_connection(
            url, baud=baud, source_system=SOURCE_SYSTEM, source_component=SOURCE_COMPONENT,
            autoreconnect=True)
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, name="mavlink-reader", daemon=True)
        self._reader.start()
        if not self._wait(lambda: self.target_system != 0, timeout):
            self.disconnect()
            raise VehicleError(f"{url}: {timeout:.0f} sn içinde otopilot heartbeat'i gelmedi")
        self._apply_signing()
        self._request_version()

    def disconnect(self) -> None:
        self._stop.set()
        if self._reader and self._reader is not threading.current_thread():
            self._reader.join(timeout=2)
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = None
        self._reader = None

    def _wait(self, predicate, timeout: float) -> bool:
        end = time.monotonic() + timeout
        with self._cv:
            while not predicate():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(left)
        return True

    def _read_loop(self) -> None:
        from .safety import PRESENCE
        last_hb_sent = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            # GCS heartbeat'i yalnız bir operatör ekranı izlerken gönderilir. Tarayıcı kapanır/ağ koparsa
            # heartbeat kesilir ve araçtaki GCS failsafe'i (FS_GCS_ENABLE) devreye girebilir.
            if now - last_hb_sent > 1.0 and (PRESENCE.active() or self.always_heartbeat):
                try:
                    self.conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                                 mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                except Exception:
                    pass
                last_hb_sent = now
            try:
                msg = self.conn.recv_match(blocking=True, timeout=0.3)
            except Exception:
                time.sleep(0.2)
                continue
            if msg is None:
                continue
            self._handle(msg)

    def _handle(self, msg) -> None:
        t = msg.get_type()
        src = msg.get_srcSystem()
        with self._cv:
            if t == "HEARTBEAT":
                if msg.type == mavutil.mavlink.MAV_TYPE_GCS and src != SOURCE_SYSTEM:
                    self.other_gcs[src] = time.monotonic()
                if msg.autopilot != mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA:
                    return
                if self.target_system in (0, src):
                    self.target_system = src
                    self.target_component = msg.get_srcComponent()
                    self.last_heartbeat = time.monotonic()
                    self.vehicle_signed = packet_signed(msg)
                    self.armed = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                    self.vehicle_type = msg.type
            elif src != self.target_system:
                return
            elif t == "PARAM_VALUE":
                name = msg.param_id.rstrip("\x00") if isinstance(msg.param_id, str) else msg.param_id
                self.params[name] = float(msg.param_value)
                self.param_types[name] = msg.param_type
                self.param_count = msg.param_count
                if msg.param_index != 65535:
                    self.param_indexes.add(msg.param_index)
                self._seq += 1
                self.param_seq[name] = self._seq
            elif t == "AUTOPILOT_VERSION":
                v = msg.flight_sw_version
                self.fw_version = f"{(v >> 24) & 0xFF}.{(v >> 16) & 0xFF}.{(v >> 8) & 0xFF}"
            elif t == "STATUSTEXT":
                text = clean_text(msg.text)
                self.statustext.append(text)
                del self.statustext[:-100]
                if not self.fw_version and text.startswith("ArduCopter V"):
                    self.fw_version = text.split()[1].lstrip("V")
            if src == self.target_system:
                for hook in self.hooks:
                    try:
                        hook(msg)
                    except Exception:   # telemetri ayrıştırma hatası bağlantıyı düşürmemeli
                        pass
            self._cv.notify_all()

    def _request_version(self) -> None:
        self.conn.mav.command_long_send(
            self.target_system, self.target_component,
            mavutil.mavlink.MAV_CMD_REQUEST_MESSAGE, 0,
            mavutil.mavlink.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0)
        self._wait(lambda: self.fw_version is not None, 3)

    def _require(self, allow_armed: bool = False) -> None:
        if not self.connected:
            raise VehicleError("Araç bağlı değil")
        if self.armed and not allow_armed:
            raise VehicleError("Araç ARM durumda: parametre yazma ve yeniden başlatma engellendi")

    # ------------------------------------------------------------ parametreler
    def fetch_params(self, timeout: float = 60.0) -> int:
        self._require(allow_armed=True)
        with self._op_lock:
            with self._cv:
                self.params.clear()
                self.param_types.clear()
                self.param_indexes.clear()
                self.param_count = 0
                self.params_loading = True
            try:
                self.conn.mav.param_request_list_send(self.target_system, self.target_component)
                end = time.monotonic() + timeout
                for _attempt in range(4):
                    # Akış durana kadar bekle (1.5 sn yeni mesaj gelmezse)
                    while time.monotonic() < end:
                        before = self._seq
                        self._wait(lambda b=before: self._seq != b, 1.5)
                        if self._seq == before:
                            break
                    if not self.param_count:
                        self.conn.mav.param_request_list_send(self.target_system, self.target_component)
                        continue
                    missing = [i for i in range(self.param_count) if i not in self.param_indexes]
                    if not missing:
                        break
                    for i in missing[:200]:
                        self.conn.mav.param_request_read_send(
                            self.target_system, self.target_component, b"", i)
                missing = self.param_count - len(self.param_indexes)
                if not self.param_count or missing > 0:
                    raise VehicleError(f"Parametre listesi eksik indi ({len(self.params)}/{self.param_count})")
                return len(self.params)
            finally:
                self.params_loading = False

    def set_param(self, name: str, value: float, retries: int = 3, timeout: float = 1.5) -> float:
        """Parametreyi yazar ve araçtan dönen değerle doğrular. Doğrulanan değeri döner."""
        ptype = self.param_types.get(name, mavutil.mavlink.MAV_PARAM_TYPE_REAL32)
        for _ in range(retries):
            seq0 = self.param_seq.get(name, 0)
            self.conn.mav.param_set_send(self.target_system, self.target_component,
                                         name.encode(), float(value), ptype)
            if self._wait(lambda: self.param_seq.get(name, 0) != seq0, timeout):
                got = self.params[name]
                if same_value(got, value):
                    return got
                # ArduPilot değeri reddetti/yuvarladı: tekrar denemenin anlamı yok
                raise VehicleError(f"{name}: {value:g} yazıldı, araç {got:g} döndürdü")
        raise VehicleError(f"{name}: araçtan onay gelmedi")

    def reboot(self) -> None:
        self._require()
        self.conn.mav.command_long_send(
            self.target_system, self.target_component,
            mavutil.mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, 0, 1, 0, 0, 0, 0, 0, 0)
        with self._cv:
            self.params.clear()
            self.param_count = 0
            self.last_heartbeat = 0  # heartbeat yeniden gelene kadar "bağlı değil"

    def backup(self) -> Path:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        path = BACKUP_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}_sys{self.target_system}.param"
        header = f"Yedek: sistem {self.target_system}, ArduCopter {self.fw_version or '?'}"
        path.write_text(paramfile.dumps(self.params, header), encoding="utf-8")
        path.chmod(0o600)                    # yedek parametre dosyası yalnız sahibine açık
        return path

    # ------------------------------------------------------------ toplu yazma
    def start_write(self, wanted: list[dict]) -> WriteJob:
        """wanted: [{"name", "value", "bits"?}]  -> arka planda yazma işi başlatır."""
        self._require()
        job = WriteJob(id=uuid.uuid4().hex[:8], total=len(wanted))
        self.jobs[job.id] = job
        threading.Thread(target=self._run_write, args=(job, wanted), daemon=True).start()
        return job

    def _run_write(self, job: WriteJob, wanted: list[dict]) -> None:
        try:
            if not self.params or len(self.params) < self.param_count:
                job.phase = "parametreler okunuyor"
                self.fetch_params()
            job.phase = "yedek alınıyor"
            job.backup = str(self.backup())

            meta_ver = versions.closest_version(self.fw_version)
            order = {n: i for i, n in enumerate(ENABLERS)}
            pending = sorted(wanted, key=lambda p: (order.get(p["name"], len(order)), p["name"]))
            results: dict[str, dict] = {}

            for round_no in range(2):
                job.phase = "yazılıyor" if round_no == 0 else "yeni görünen parametreler yazılıyor"
                still_missing = []
                for p in pending:
                    name = p["name"]
                    if self.armed:
                        raise VehicleError("Yazma sırasında araç ARM edildi, durduruldu")
                    if name not in self.params:
                        still_missing.append(p)
                        continue
                    old = self.params[name]
                    value = float(p["value"])
                    if p.get("bits") is not None:
                        value = float(int(old) | int(p["bits"]))
                    if same_value(old, value):
                        results[name] = {"name": name, "status": "same", "old": old, "new": value}
                    else:
                        try:
                            got = self.set_param(name, value)
                            reboot = versions.describe(name, meta_ver)["reboot"]
                            job.reboot_needed |= reboot
                            results[name] = {"name": name, "status": "written", "old": old, "new": got,
                                             "reboot": reboot}
                        except VehicleError as e:
                            results[name] = {"name": name, "status": "failed", "old": old, "new": value,
                                             "error": str(e)}
                    job.done = len(results)
                pending = still_missing
                if not pending:
                    break
                # Etkinleştirilen grupların alt parametreleri (ör. INS_HNTCH_*) listeye girmiş olabilir
                job.phase = "parametre listesi tazeleniyor"
                self.fetch_params()

            for p in pending:
                results[p["name"]] = {"name": p["name"], "status": "not_on_vehicle", "new": p["value"]}
                job.reboot_needed = True
            job.results = [results[p["name"]] for p in wanted if p["name"] in results]
            job.done = len(job.results)
            job.state = "done"
            job.phase = "tamamlandı"
        except Exception as e:  # noqa: BLE001
            job.state = "failed"
            job.error = str(e)
            job.phase = "hata"


VEHICLE = Vehicle()
