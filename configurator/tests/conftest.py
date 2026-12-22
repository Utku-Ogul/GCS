import os
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
os.environ.setdefault("MAVLINK20", "1")          # like app/link.py; must be set before anything imports pymavlink

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_signing_keys(tmp_path, monkeypatch):
    """No test may touch the real ~/.config/gcs-configurator/signing_keys.json."""
    from app import vehicle
    monkeypatch.setattr(vehicle, "SIGNING_FILE", tmp_path / "signing" / "signing_keys.json")


@pytest.fixture(autouse=True)
def _isolated_server_state(tmp_path, monkeypatch):
    """Settings of the user are never read or written, and no test inherits the control lease of another one."""
    from app.observers import DOOR
    from app.operators import OPERATORS
    from app.settings import SETTINGS
    monkeypatch.setattr(SETTINGS, "path", tmp_path / "cfg" / "settings.json")
    SETTINGS.reload()
    OPERATORS.reset()
    yield
    OPERATORS.reset()
    DOOR.close()


@pytest.fixture(autouse=True)
def _isolated_recordings(tmp_path, monkeypatch):
    from app import telemetry
    monkeypatch.setattr(telemetry, "TLOG_DIR", tmp_path / "tlogs")


@pytest.fixture(autouse=True)
def _isolated_backups(tmp_path, monkeypatch):
    from app import main, vehicle
    for module in (main, vehicle):
        monkeypatch.setattr(module, "BACKUP_DIR", tmp_path / "backups")
