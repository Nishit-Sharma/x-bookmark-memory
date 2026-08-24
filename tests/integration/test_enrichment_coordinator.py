from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.ingest.xarchive import XArchiveSource


def test_coordinator_enqueues_missing_link_media_and_thread_work(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    coordinator = EnrichmentCoordinator(db, tmp_path)

    queued = coordinator.enqueue_all()
    second = coordinator.enqueue_all()

    assert queued >= 5
    assert second == 0
    assert db.count("jobs") == queued
