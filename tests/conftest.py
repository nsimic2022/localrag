import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _own_settings(tmp_path, monkeypatch):
    """Every test gets its own empty settings.json / secrets.dat – never the developer's."""
    import config
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "secrets.dat")
    monkeypatch.setattr(config, "_ORIGINAL", {})
    monkeypatch.delenv("LOCALRAG_ORIGINAL", raising=False)
    (tmp_path / "settings.json").write_text('{"values": {}, "llm": {"active": "", "profiles": []}}', encoding="utf-8")
