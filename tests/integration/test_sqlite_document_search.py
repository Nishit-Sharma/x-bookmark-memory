from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.provenance import canonical_json_hash
from xbookmark.search.service import SearchService


def test_sqlite_fts_searches_enriched_child_documents(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    text = "A linked article explains episodic retrieval buffers and durable execution context."
    db.upsert_document(
        document_id="linked_page:1003:test",
        parent_tweet_id="1003",
        kind="linked_page",
        text=text,
        provenance={"fixture": True},
        content_hash=canonical_json_hash({"text": text}),
    )

    results = SearchService(db).search("episodic retrieval", limit=5)

    assert [result.tweet_id for result in results] == ["1003"]
    assert results[0].matched_document_kind == "linked_page"
    assert "episodic retrieval" in results[0].snippet.lower()
    db.close()


def test_kind_filter_applies_to_matched_document_kind(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    text = "memory phrase only in the linked document"
    db.upsert_document(
        document_id="linked_page:1003:test",
        parent_tweet_id="1003",
        kind="linked_page",
        text=text,
        provenance={},
        content_hash=canonical_json_hash({"text": text}),
    )

    linked = SearchService(db).search("memory kind:linked_page", limit=10)
    tweet = SearchService(db).search("memory kind:tweet", limit=10)

    assert [result.tweet_id for result in linked] == ["1003"]
    assert all(result.matched_document_kind == "tweet" for result in tweet)
    assert "1003" not in [result.tweet_id for result in tweet]
    db.close()
