from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from xbookmark.deployment import source_runtime_path
from xbookmark.paths import ArchivePaths


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data_dir: Path = ArchivePaths.defaults().data_dir
    log_level: str = "INFO"
    source_adapter: str = "tweetxvault"
    tweetxvault_executable: str = "tweetxvault"
    tweetxvault_source_runtime: Path | None = None
    tweetxvault_export_path: Path | None = None
    tweetxvault_browser: str | None = None
    tweetxvault_profile_path: Path | None = None
    tweetxvault_timeout_seconds: float = 60.0
    x_api_user_id: str | None = None
    x_api_access_token: str | None = None
    enrichment_concurrency: int = 4
    link_crawl_timeout_seconds: float = 15.0
    link_max_bytes: int = 8 * 1024 * 1024
    media_max_bytes: int = 250 * 1024 * 1024
    transcription_max_seconds: int = 60 * 60
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    allow_external_vision: bool = False
    vision_provider: str | None = None
    vision_model: str | None = "gpt-5.6-luna"

    @classmethod
    def load(cls, config_path: Path | None = None) -> Settings:
        defaults = ArchivePaths.defaults()
        path = config_path or Path(os.getenv("XBOOKMARK_CONFIG_PATH", str(defaults.config_path)))
        values: dict[str, Any] = {}
        if path.exists():
            with path.open("rb") as handle:
                loaded = tomllib.load(handle)
            if isinstance(loaded, dict):
                values.update(loaded)

        env_map: dict[str, tuple[str, type[Any]]] = {
            "XBOOKMARK_DATA_DIR": ("data_dir", Path),
            "XBOOKMARK_LOG_LEVEL": ("log_level", str),
            "XBOOKMARK_SOURCE_ADAPTER": ("source_adapter", str),
            "XBOOKMARK_TWEETXVAULT_EXECUTABLE": ("tweetxvault_executable", str),
            "XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME": ("tweetxvault_source_runtime", Path),
            "XBOOKMARK_TWEETXVAULT_EXPORT_PATH": ("tweetxvault_export_path", Path),
            "XBOOKMARK_TWEETXVAULT_BROWSER": ("tweetxvault_browser", str),
            "XBOOKMARK_TWEETXVAULT_PROFILE_PATH": ("tweetxvault_profile_path", Path),
            "XBOOKMARK_TWEETXVAULT_TIMEOUT_SECONDS": ("tweetxvault_timeout_seconds", float),
            "XBOOKMARK_X_API_USER_ID": ("x_api_user_id", str),
            "XBOOKMARK_X_API_ACCESS_TOKEN": ("x_api_access_token", str),
        }
        for env_name, (field, caster) in env_map.items():
            if raw := os.getenv(env_name):
                values[field] = caster(raw)

        if raw := os.getenv("XBOOKMARK_ALLOW_EXTERNAL_VISION"):
            values["allow_external_vision"] = raw.lower() in {"1", "true", "yes", "on"}
        if not values.get("tweetxvault_source_runtime"):
            staged = source_runtime_path()
            if staged is not None:
                values["tweetxvault_source_runtime"] = staged
        return cls.model_validate(values)
