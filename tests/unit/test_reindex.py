from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.index.reindex import ReindexService
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.models import DocumentRecord


class RecordingIndex:
    def __init__(self) -> None:
        self.documents: list[DocumentRecord] = []
        self.batch_sizes: list[int] = []

    def index_documents(self, documents: list[DocumentRecord]) -> int:
        self.batch_sizes.append(len(documents))
        self.documents.extend(documents)
        return len(documents)


def test_reindex_only_indexes_dirty_documents(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    index = RecordingIndex()

    count = ReindexService(db, index).run(batch_size=2)
    second = ReindexService(db, index).run()

    assert count == 3
    assert second == 0
    assert index.batch_sizes == [2, 1]
    assert [document.document_id for document in index.documents] == [
        "tweet:1001",
        "tweet:1002",
        "tweet:1003",
    ]
