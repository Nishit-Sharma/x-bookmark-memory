from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TextIO

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import build_enrichment_coordinator
from xbookmark.ingest.base import BookmarkSource


class SyncAlreadyRunning(RuntimeError):
    pass


class ProcessLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: TextIO | None = None

    def __enter__(self) -> ProcessLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                if handle.tell() == 0:
                    handle.write(" ")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError) as exc:
            handle.close()
            raise SyncAlreadyRunning("bookmark sync is already running") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._handle = handle
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(  # type: ignore[attr-defined]
                    self._handle.fileno(),
                    msvcrt.LK_UNLCK,  # type: ignore[attr-defined]
                    1,
                )
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None


@dataclass(frozen=True)
class SyncSummary:
    inserted: int = 0
    updated: int = 0
    queued: int = 0
    enriched: int = 0
    failed_enrichment: int = 0
    already_running: bool = False


class SyncService:
    def __init__(
        self,
        db: ArchiveDB,
        data_dir: Path,
        *,
        settings: Settings | None = None,
        before_checkpoint: Callable[[], None] | None = None,
    ) -> None:
        self.db = db
        self.data_dir = data_dir
        self.settings = settings or Settings.load().model_copy(update={"data_dir": data_dir})
        self.before_checkpoint = before_checkpoint

    def run(
        self,
        source: BookmarkSource,
        *,
        source_name: str | None = None,
        enrich_budget: int = 100,
        enrich: bool = True,
    ) -> SyncSummary:
        name = source_name or str(getattr(source, "name", source.__class__.__name__.lower()))
        lock = ProcessLock(self.data_dir / "sync.lock")
        try:
            with lock:
                cursor = self.db.get_source_checkpoint(name)
                bookmarks = list(source.iter_bookmarks(cursor))
                inserted = 0
                updated = 0
                with self.db.connection:
                    for bookmark in bookmarks:
                        result = self.db.upsert_source_bookmark(bookmark, commit=False)
                        inserted += int(result.inserted)
                        updated += int(result.updated)
                    if self.before_checkpoint is not None:
                        self.before_checkpoint()
                    self.db.set_source_checkpoint(name, source.checkpoint(), commit=False)

                if not enrich:
                    return SyncSummary(inserted=inserted, updated=updated)
                coordinator = build_enrichment_coordinator(self.db, self.settings)
                queued = coordinator.enqueue_all()
                worker = coordinator.process(budget=enrich_budget)
                return SyncSummary(
                    inserted=inserted,
                    updated=updated,
                    queued=queued,
                    enriched=worker.completed,
                    failed_enrichment=worker.failed,
                )
        except SyncAlreadyRunning:
            return SyncSummary(already_running=True)
