from collections.abc import Iterator
from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.ingest.sync import SyncService
from xbookmark.models import SourceAuthor, SourceBookmark, SourceCursor


class OneBookmarkSource:
    def __init__(self) -> None:
        self._checkpoint: SourceCursor | None = None

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        assert cursor is None or cursor.value == "done"
        yield SourceBookmark(
            tweet_id="1",
            canonical_url="https://x.com/u/status/1",
            text="one",
            author=SourceAuthor(author_id="u", username="u", display_name="U"),
            raw_payload={"id": "1", "unknown": True},
            source_adapter="test-source",
        )
        self._checkpoint = SourceCursor(value="done")

    def checkpoint(self) -> SourceCursor | None:
        return self._checkpoint


def test_sync_failure_before_checkpoint_commit_rolls_back_batch_and_resumes(tmp_path: Path) -> None:
    db_path = tmp_path / "archive.sqlite3"
    db = ArchiveDB.open(db_path)
    service = SyncService(
        db, tmp_path, before_checkpoint=lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    with pytest.raises(RuntimeError, match="boom"):
        service.run(OneBookmarkSource(), source_name="test-source", enrich=False, enrich_budget=0)
    db.close()

    db = ArchiveDB.open(db_path)
    assert db.count("bookmarks") == 0
    assert db.get_source_checkpoint("test-source") is None

    summary = SyncService(db, tmp_path).run(
        OneBookmarkSource(), source_name="test-source", enrich=False, enrich_budget=0
    )

    assert summary.inserted == 1
    assert db.count("bookmarks") == 1
    assert db.get_source_checkpoint("test-source") == SourceCursor(value="done")
    db.close()
