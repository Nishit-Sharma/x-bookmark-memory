from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.enrich.links import LinkExtractor
from xbookmark.ingest.xarchive import XArchiveSource


def test_html_fixture_becomes_linked_page_document(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    link = db.list_links("1001")[0]
    extractor = LinkExtractor()

    page = extractor.extract_bytes(
        "https://example.com/agent-memory",
        (fixture_dir / "page.html").read_bytes(),
        content_type="text/html; charset=utf-8",
    )
    db.store_link_extraction(link["id"], page)

    results = db.search_linked_content("provenance", limit=5)
    assert results[0]["parent_tweet_id"] == "1001"
    assert "agent can inspect" in results[0]["text"]
