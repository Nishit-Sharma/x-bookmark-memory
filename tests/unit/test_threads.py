from datetime import UTC, datetime, timedelta
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.enrich.threads import build_thread_document
from xbookmark.models import SourceAuthor, SourceBookmark


def test_thread_document_is_chronological_and_separate(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    author = SourceAuthor(author_id="a", username="alice", display_name="Alice")
    later = SourceBookmark(
        tweet_id="2",
        canonical_url="https://x.com/alice/status/2",
        text="second",
        created_at=datetime(2026, 1, 1, 1, tzinfo=UTC),
        conversation_id="thread-1",
        author=author,
        raw_payload={"id": "2"},
        source_adapter="fixture",
    )
    earlier = SourceBookmark(
        tweet_id="1",
        canonical_url="https://x.com/alice/status/1",
        text="first",
        created_at=datetime(2026, 1, 1, 0, tzinfo=UTC),
        conversation_id="thread-1",
        author=author,
        raw_payload={"id": "1"},
        source_adapter="fixture",
    )
    db.upsert_source_bookmark(later)
    db.upsert_source_bookmark(earlier)

    document_id = build_thread_document(db, "2")
    docs = {doc.document_id: doc for doc in db.iter_documents()}

    assert document_id == "thread:thread-1"
    assert docs[document_id].text.index("first") < docs[document_id].text.index("second")
    assert "tweet:1" in docs and "tweet:2" in docs
