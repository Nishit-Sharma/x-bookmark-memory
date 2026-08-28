from pathlib import Path

from xbookmark.config import Settings


def test_environment_overrides_toml(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('data_dir = "/from/toml"\nlog_level = "INFO"\n')
    monkeypatch.setenv("XBOOKMARK_DATA_DIR", str(tmp_path / "from-env"))

    settings = Settings.load(config_path)

    assert settings.data_dir == tmp_path / "from-env"
    assert settings.log_level == "INFO"


def test_tweetxvault_browser_settings_are_read_from_environment(
    tmp_path: Path, monkeypatch
) -> None:
    profile = tmp_path / "Default"
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_BROWSER", "helium")
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_PROFILE_PATH", str(profile))

    settings = Settings.load(tmp_path / "missing.toml")

    assert settings.tweetxvault_browser == "helium"
    assert settings.tweetxvault_profile_path == profile


def test_official_api_credentials_are_read_from_environment_only(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XBOOKMARK_X_API_USER_ID", "123")
    monkeypatch.setenv("XBOOKMARK_X_API_ACCESS_TOKEN", "secret-token")
    monkeypatch.setenv("XBOOKMARK_SOURCE_ADAPTER", "official_api")

    settings = Settings.load(tmp_path / "missing.toml")

    assert settings.x_api_user_id == "123"
    assert settings.x_api_access_token == "secret-token"
    assert settings.source_adapter == "official_api"
