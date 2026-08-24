from pathlib import Path

from xbookmark.config import Settings


def test_environment_overrides_toml(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('data_dir = "/from/toml"\nlog_level = "INFO"\n')
    monkeypatch.setenv("XBOOKMARK_DATA_DIR", str(tmp_path / "from-env"))

    settings = Settings.load(config_path)

    assert settings.data_dir == tmp_path / "from-env"
    assert settings.log_level == "INFO"
