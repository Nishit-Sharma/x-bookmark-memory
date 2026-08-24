from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir


@dataclass(frozen=True)
class ArchivePaths:
    data_dir: Path
    config_path: Path

    @property
    def database(self) -> Path:
        return self.data_dir / "archive.sqlite3"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "lancedb"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @classmethod
    def defaults(cls) -> "ArchivePaths":
        return cls(
            data_dir=Path(user_data_dir("x-bookmark-memory", appauthor=False)),
            config_path=Path(user_config_dir("x-bookmark-memory", appauthor=False)) / "config.toml",
        )
