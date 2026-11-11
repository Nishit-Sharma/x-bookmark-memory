from pathlib import Path

import pytest


@pytest.fixture
def fixture_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch):
    """Never read private runtime config in synthetic tests."""
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "no-user-config.toml"))
    monkeypatch.setenv("XBOOKMARK_DATA_DIR", str(tmp_path / "default-archive"))
    monkeypatch.setenv("XBOOKMARK_ALLOW_EXTERNAL_VISION", "false")
