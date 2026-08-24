from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.search.service import SearchService


def test_xarchive_import_is_idempotent(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    source = XArchiveSource(fixture_dir / "xarchive.json")

    for _ in range(2):
        for bookmark in source.iter_bookmarks(None):
            db.upsert_source_bookmark(bookmark)

    assert db.count("bookmarks") == 3
    assert db.count("raw_records") == 3
    assert db.count("authors") == 2
    assert db.count("media") == 1
    assert db.count("links") == 1
    assert db.count("bookmark_collections") == 3

    detail = db.get_bookmark("1001")
    assert detail is not None
    assert detail["author"]["username"] == "alice"
    assert detail["collections"] == ["AI"]
    assert detail["raw_payload"]["extra_unknown"] == {"keep": True}


def test_sqlite_search_can_filter_author_and_media(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    service = SearchService(db)

    author_hits = service.search("memory from:alice", limit=10)
    media_hits = service.search("walkthrough has:media", limit=10)

    assert [hit.tweet_id for hit in author_hits] == ["1001"]
    assert [hit.tweet_id for hit in media_hits] == ["1002"]
