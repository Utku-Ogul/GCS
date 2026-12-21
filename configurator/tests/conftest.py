import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_signing_keys(tmp_path, monkeypatch):
    """No test may touch the real ~/.config/gcs-configurator/signing_keys.json."""
    from app import vehicle
    monkeypatch.setattr(vehicle, "SIGNING_FILE", tmp_path / "signing" / "signing_keys.json")
