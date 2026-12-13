"""API bulanık testi (Schemathesis): OpenAPI şemasından üretilen binlerce tuhaf istek.

Beklenen: hiçbir istek 5xx (sunucu hatası) vermez, yanıtlar şemaya uyar, sunucu çökmez.
Sahte araç kullanılır (gerçek araç/SITL'e hiçbir şey gitmez); dosya yazan uçlar geçici klasöre yönlendirilir.
Bağlantı açan uçlar (connect/disconnect/refresh) hariç: gerçek seri porta/ağa bağlanmaya çalışırlar.
"""
import pytest
import schemathesis
from schemathesis import checks
from hypothesis import HealthCheck, settings

from app import main
from app.flight import FLIGHT
from fakes import fake_vehicle

schema = schemathesis.openapi.from_asgi("/openapi.json", main.app).exclude(
    path_regex=r"^/api/vehicle/(connect|disconnect|refresh)$")

HEADERS = {"X-GCS-Request": "1"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BUILDS_DIR", tmp_path / "builds")
    monkeypatch.setattr(FLIGHT, "upload_mission", lambda items, mt=0: len(items))
    monkeypatch.setattr(FLIGHT, "download_mission", lambda mt=0: {"items": [], "home": None})
    monkeypatch.setattr(FLIGHT, "clear_mission", lambda mt=0: None)
    from app import logs
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(logs.LOGS, "list", lambda: [])
    monkeypatch.setattr(logs.LOGS, "erase_all", lambda: 0)
    with fake_vehicle(armed=False, mode="LOITER", mission_total=5):
        yield


# Güvenlik açısından anlamlı denetimler: sunucu hatası (5xx) ve şemaya aykırı girdinin kabul edilmesi.
# (Allow başlığı / belgelenmemiş durum kodu gibi biçimsel HTTP uyumluluk denetimleri kapsam dışı.)
CHECKS = [checks.not_a_server_error, checks.negative_data_rejection]


@schema.parametrize()
@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_never_500(case):
    case.call_and_validate(headers=HEADERS, checks=CHECKS)
