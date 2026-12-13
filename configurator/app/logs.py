"""DataFlash kayıtları (araçtaki .bin uçuş kayıtları) — MAVLink LOG protokolü.

Liste: LOG_REQUEST_LIST → LOG_ENTRY (id, boyut, zaman). İndirme: LOG_REQUEST_DATA → LOG_DATA (90 baytlık parçalar);
kayıp parçalar boşluk tablosundan tekrar istenir. ArduPilot ARM iken kayıt isteklerini yok sayar, bu yüzden
indirme/silme yalnız DISARM iken yapılır. İndirilen kayıt sunucuda saklanır ve kısa bir özet çıkarılır.
"""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from pymavlink import mavutil

from .vehicle import VEHICLE, Vehicle, VehicleError

M = mavutil.mavlink
LOG_DIR = Path(os.environ.get("GCS_LOG_DIR", Path(__file__).resolve().parent.parent / "logs"))
CHUNK = 90
NAME_RE = re.compile(r"^[0-9]{8}-[0-9]{6}_log[0-9]{1,5}\.bin$")
MAX_LOG_BYTES = 2 * 1024 ** 3          # 2 GB üstü kayıt bellekte tutulmaz


@dataclass
class LogJob:
    id: str
    log_id: int
    total: int
    state: str = "running"             # running | done | failed | cancelled
    done: int = 0
    rate: float = 0.0                  # B/s
    file: str | None = None
    summary: dict | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Logs:
    def __init__(self, vehicle: Vehicle) -> None:
        self.v = vehicle
        self.entries: dict[int, dict] = {}
        self.jobs: dict[str, LogJob] = {}
        self._dl: dict | None = None          # süren indirme: {"id", "buf", "got"(set of ofs), "last"}
        self._cancel = threading.Event()
        self._lock = threading.Lock()         # aynı anda tek liste/indirme/silme
        vehicle.hooks.append(self.handle)

    # okuma döngüsünden çağrılır (vehicle._cv tutulu): hızlı olmalı
    def handle(self, msg) -> None:
        t = msg.get_type()
        if t == "LOG_ENTRY":
            # kayıt yoksa araç num_logs=0 tek giriş yollar; -1 anahtarı "yanıt geldi" işaretidir
            if msg.num_logs and msg.size:
                self.entries[msg.id] = {"id": msg.id, "size": msg.size, "time_utc": msg.time_utc,
                                        "num_logs": msg.num_logs, "last_log_num": msg.last_log_num}
            self.entries.setdefault(-1, {})["num_logs"] = msg.num_logs
        elif t == "LOG_DATA":
            d = self._dl
            if d is None or msg.id != d["id"] or msg.ofs in d["got"] or msg.ofs >= d["size"]:
                return
            n = min(msg.count, CHUNK, d["size"] - msg.ofs)
            d["buf"][msg.ofs:msg.ofs + n] = bytes(msg.data[:n])
            d["got"].add(msg.ofs)
            d["bytes"] += n
            d["last"] = time.monotonic()

    def _need(self, allow_armed: bool = False) -> None:
        if not self.v.connected:
            raise VehicleError("Araç bağlı değil")
        if self.v.armed and not allow_armed:
            raise VehicleError("Araç ARM durumda: kayıtlar yalnız DISARM iken indirilebilir/silinebilir (ArduPilot kuralı)")

    # ------------------------------------------------------------------ liste
    def list(self, timeout: float = 6.0) -> list[dict]:
        self._need()
        if self._dl:
            raise VehicleError("Kayıt indirme sürüyor")
        with self._lock:
            v = self.v
            self.entries = {}
            for _ in range(3):
                v.conn.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                if v._wait(lambda: -1 in self.entries, 2):
                    break
            else:
                raise VehicleError("Araç kayıt listesine yanıt vermedi")
            want = self.entries[-1].get("num_logs", 0)
            v._wait(lambda: len(self.entries) - 1 >= want, timeout)
            if len(self.entries) - 1 < want:      # eksik girişleri tek tek iste
                for _ in range(2):
                    v.conn.mav.log_request_list_send(v.target_system, v.target_component, 0, 0xFFFF)
                    if v._wait(lambda: len(self.entries) - 1 >= want, 3):
                        break
            v.conn.mav.log_request_end_send(v.target_system, v.target_component)
            out = sorted((e for k, e in self.entries.items() if k >= 0), key=lambda e: e["id"])
        return out

    # ------------------------------------------------------------------ indirme
    def start_download(self, log_id: int) -> LogJob:
        self._need()
        e = self.entries.get(log_id)
        if not e:
            raise VehicleError(f"Kayıt {log_id} listede yok — önce listeyi yenileyin")
        if e["size"] > MAX_LOG_BYTES:
            raise VehicleError("Kayıt çok büyük (2 GB üstü) — SD kartı bilgisayara takıp kopyalayın")
        if any(j.state == "running" for j in self.jobs.values()):
            raise VehicleError("Başka bir kayıt indiriliyor")
        job = LogJob(id=uuid.uuid4().hex[:8], log_id=log_id, total=e["size"])
        self.jobs = {k: j for k, j in self.jobs.items() if j.state == "running" or time.time() - j.started < 3600}
        self.jobs[job.id] = job
        self._cancel.clear()
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self, job: LogJob) -> None:
        v = self.v
        size = job.total
        d = {"id": job.log_id, "size": size, "buf": bytearray(size), "got": set(), "bytes": 0, "last": time.monotonic()}
        t0 = time.monotonic()
        try:
            with self._lock:
                self._dl = d
                v.conn.mav.log_request_data_send(v.target_system, v.target_component, job.log_id, 0, 0xFFFFFFFF)
                need = set(range(0, size, CHUNK))
                retries = 0
                while True:
                    time.sleep(0.25)
                    job.done = min(d["bytes"], size)
                    job.rate = job.done / max(time.monotonic() - t0, 0.01)
                    if self._cancel.is_set():
                        job.state = "cancelled"
                        return
                    if not v.connected:
                        raise VehicleError("Bağlantı koptu")
                    if v.armed:
                        raise VehicleError("Araç ARM edildi — indirme durduruldu")
                    if len(d["got"]) >= len(need):
                        break
                    if time.monotonic() - d["last"] > 1.0:      # akış durdu: ilk eksik bloktan itibaren yeniden iste
                        missing = sorted(need - d["got"])
                        retries += 1
                        if retries > 60:
                            raise VehicleError(f"Kayıt tamamlanamadı ({len(missing)} parça eksik)")
                        start = missing[0]
                        # bitişik eksik aralığı (en fazla ~64 KB) iste
                        end = start
                        for o in missing[1:]:
                            if o != end + CHUNK or o - start >= 65536:
                                break
                            end = o
                        v.conn.mav.log_request_data_send(v.target_system, v.target_component, job.log_id,
                                                         start, end - start + CHUNK)
                        d["last"] = time.monotonic()
                    else:
                        retries = 0 if d["bytes"] else retries
                v.conn.mav.log_request_end_send(v.target_system, v.target_component)
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            name = f"{time.strftime('%Y%m%d-%H%M%S')}_log{job.log_id}.bin"
            path = LOG_DIR / name
            path.write_bytes(bytes(d["buf"]))
            path.chmod(0o600)
            job.done = size
            job.file = name
            try:
                job.summary = summarize(path)
            except Exception as e:      # bozuk/eksik kayıt: dosya yine de indirilebilir
                job.summary = {"error": f"Özet çıkarılamadı: {e}"}
            job.state = "done"
        except VehicleError as e:
            job.state, job.error = "failed", str(e)
        except Exception as e:          # noqa: BLE001
            job.state, job.error = "failed", f"Beklenmeyen hata: {e}"
        finally:
            self._dl = None
            if job.state != "done":
                try:
                    v.conn.mav.log_request_end_send(v.target_system, v.target_component)
                except Exception:
                    pass

    # ------------------------------------------------------------------ silme
    def erase_all(self) -> int:
        self._need()
        if self._dl:
            raise VehicleError("Kayıt indirme sürüyor")
        v = self.v
        with self._lock:
            v.conn.mav.log_erase_send(v.target_system, v.target_component)
        time.sleep(1.5)                 # araç onay göndermez: listeyi yeniden okuyup doğrula
        left = self.list()
        return len(left)

    # ------------------------------------------------------------------ sunucudaki dosyalar
    @staticmethod
    def files() -> list[dict]:
        if not LOG_DIR.is_dir():
            return []
        out = [{"name": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime}
               for p in LOG_DIR.iterdir() if NAME_RE.match(p.name)]
        return sorted(out, key=lambda x: x["name"], reverse=True)

    @staticmethod
    def file_path(name: str) -> Path:
        if not NAME_RE.match(name):
            raise VehicleError("Geçersiz dosya adı")
        p = LOG_DIR / name
        if not p.is_file():
            raise VehicleError("Dosya yok")
        return p


def summarize(path: Path) -> dict:
    """DataFlash kaydından operatöre yararlı kısa özet: süre, irtifa, batarya, modlar, hatalar, titreşim."""
    from pymavlink import DFReader
    r = DFReader.DFReader_binary(str(path), zero_time_base=True)
    want = {"BARO", "CTUN", "BAT", "MODE", "ERR", "MSG", "VIBE", "GPS", "EV"}
    t_first = t_last = None
    max_alt = None
    min_v = None
    max_cur = None
    used_mah = None
    modes: list[str] = []
    errs: list[str] = []
    msgs: list[str] = []
    vibe = [0.0, 0.0, 0.0]
    clip = 0
    max_sats = 0
    vehicle = None
    n = 0
    while True:
        m = r.recv_match(type=want)
        if m is None:
            break
        n += 1
        t = getattr(m, "_timestamp", None)
        if t is not None:
            t_first = t if t_first is None else t_first
            t_last = t
        k = m.get_type()
        if k == "CTUN" and hasattr(m, "Alt"):
            max_alt = m.Alt if max_alt is None else max(max_alt, m.Alt)
        elif k == "BARO" and max_alt is None and hasattr(m, "Alt"):
            pass
        elif k == "BAT":
            if getattr(m, "Volt", 0) > 1:
                min_v = m.Volt if min_v is None else min(min_v, m.Volt)
            if hasattr(m, "Curr"):
                max_cur = m.Curr if max_cur is None else max(max_cur, m.Curr)
            if hasattr(m, "CurrTot"):
                used_mah = m.CurrTot
        elif k == "MODE":
            name = r.flightmode if hasattr(r, "flightmode") else str(getattr(m, "Mode", "?"))
            if not modes or modes[-1] != name:
                modes.append(name)
        elif k == "ERR":
            errs.append(f"Alt sistem {m.Subsys} kod {m.ECode}")
        elif k == "MSG":
            text = str(getattr(m, "Message", ""))
            if vehicle is None and text.startswith(("ArduCopter", "ArduPlane", "ArduRover", "ArduSub")):
                vehicle = text
            if re.search(r"(?i)error|fail|crash|failsafe|ekf|bad|warn|lost|emergency", text):
                msgs.append(text)
        elif k == "VIBE":
            vibe = [max(vibe[0], m.VibeX), max(vibe[1], m.VibeY), max(vibe[2], m.VibeZ)]
            clip = max(clip, int(getattr(m, "Clip", 0) or getattr(m, "Clip0", 0) or 0))
        elif k == "GPS":
            max_sats = max(max_sats, int(getattr(m, "NSats", 0) or 0))
    dur = (t_last - t_first) if t_first is not None and t_last is not None else 0
    notes = []
    if max(vibe) > 30:
        notes.append(f"Titreşim yüksek (en fazla {max(vibe):.0f} m/s² — 30 üstü sorunlu)")
    if clip > 0:
        notes.append(f"IMU kırpılma (clip) {clip} — titreşim sensör sınırını aşmış")
    if errs:
        notes.append(f"{len(errs)} hata kaydı (ERR)")
    return {"duration_s": round(dur, 1), "max_alt_m": None if max_alt is None else round(max_alt, 1),
            "min_voltage": None if min_v is None else round(min_v, 2), "max_current": None if max_cur is None else round(max_cur, 1),
            "used_mah": None if used_mah is None else round(used_mah), "modes": modes[:40], "errors": errs[:40],
            "messages": msgs[:40], "vibe_max": [round(x, 1) for x in vibe], "clip": clip, "max_sats": max_sats,
            "vehicle": vehicle, "records": n, "notes": notes}


LOGS = Logs(VEHICLE)
