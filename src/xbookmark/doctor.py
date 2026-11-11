from __future__ import annotations

import importlib.util
import shutil
import sqlite3
from collections.abc import Callable

from xbookmark.config import Settings
from xbookmark.models import CheckResult


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


class Doctor:
    def __init__(
        self,
        settings: Settings,
        *,
        which: Callable[[str], str | None] = shutil.which,
        module_available: Callable[[str], bool] = _module_available,
    ) -> None:
        self.settings = settings
        self.which = which
        self.module_available = module_available

    def _path_check(self) -> CheckResult:
        exists = self.settings.data_dir.is_dir()
        return CheckResult(
            name="data_path",
            status="ok" if exists else "warning",
            message="directory exists" if exists else "not initialized; no directory created",
        )

    def _sqlite_check(self) -> CheckResult:
        path = self.settings.data_dir / "archive.sqlite3"
        if not path.exists():
            return CheckResult(
                name="sqlite", status="warning", message="not initialized; no database created"
            )
        wal = path.with_name(path.name + "-wal")
        if wal.exists() and wal.stat().st_size:
            return CheckResult(
                name="sqlite", status="warning", message="active WAL; quiescent snapshot required"
            )
        try:
            connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                result = connection.execute("PRAGMA integrity_check").fetchone()
            finally:
                connection.close()
            if not result or result[0] != "ok":
                return CheckResult(name="sqlite", status="error", message="integrity check failed")
            return CheckResult(name="sqlite", status="ok", message="integrity check passed")
        except sqlite3.Error as exc:
            return CheckResult(name="sqlite", status="error", message=str(exc))

    def _source_check(self) -> CheckResult:
        if self.settings.source_adapter == "tweetxvault":
            path = self.settings.tweetxvault_export_path
            if path is not None and path.expanduser().is_file():
                return CheckResult(name="tweetxvault", status="ok", message="export path found")
            if self.which(self.settings.tweetxvault_executable):
                return CheckResult(name="tweetxvault", status="ok", message="executable found")
            return CheckResult(
                name="tweetxvault",
                status="warning",
                message="tweetxvault executable/export path not found",
            )
        if self.settings.source_adapter == "official_api":
            if self.settings.x_api_user_id and self.settings.x_api_access_token:
                return CheckResult(
                    name="official_api", status="ok", message="OAuth settings present"
                )
            return CheckResult(
                name="official_api",
                status="warning",
                message="OAuth user ID or access token missing",
            )
        return CheckResult(
            name="source",
            status="warning",
            message=f"unknown source: {self.settings.source_adapter}",
        )

    def run(self) -> list[CheckResult]:
        results = [self._path_check(), self._sqlite_check(), self._source_check()]
        for module, name, extra in (
            ("lancedb", "lancedb", "search"),
            ("fastembed", "fastembed", "search"),
            ("PIL", "pillow", "search"),
            ("transformers", "transformers", "search"),
            ("torch", "torch", "search"),
            ("faster_whisper", "faster_whisper", "transcribe"),
        ):
            available = self.module_available(module)
            results.append(
                CheckResult(
                    name=name,
                    status="ok" if available else "warning",
                    message="available"
                    if available
                    else f"optional dependency missing; install [{extra}]",
                )
            )
        for binary, feature in (("tesseract", "ocr"), ("ffmpeg", "transcription")):
            found = self.which(binary)
            results.append(
                CheckResult(
                    name=binary,
                    status="ok" if found else "warning",
                    message=str(found) if found else f"optional {feature} binary missing",
                )
            )
        index = self.settings.data_dir / "lancedb"
        results.append(
            CheckResult(
                name="search_index",
                status="warning",
                message="index directory exists; model and coverage not verified"
                if index.exists()
                else "index not built; explicit reindex required",
            )
        )
        return results
