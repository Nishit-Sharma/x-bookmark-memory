from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.mcp.server import create_mcp_server
from xbookmark.mcp.tools import BookmarkTools


def _seed(tmp_path: Path, fixture_dir: Path) -> ArchiveDB:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    return db


def test_search_and_get_bookmark_are_read_only(tmp_path: Path, fixture_dir: Path) -> None:
    db = _seed(tmp_path, fixture_dir)
    tools = BookmarkTools(db)

    results = tools.search_bookmarks("memory", limit=5)
    detail = tools.get_bookmark(results[0]["tweet_id"])

    assert detail["tweet_id"] == results[0]["tweet_id"]
    assert not hasattr(tools, "delete_bookmark")
    assert not hasattr(tools, "sync")


def test_thread_author_and_media_queries(tmp_path: Path, fixture_dir: Path) -> None:
    db = _seed(tmp_path, fixture_dir)
    tools = BookmarkTools(db)

    authors = tools.search_authors("Alice", limit=10)
    thread = tools.get_thread("1001")
    media = tools.get_media_text("m1")

    assert authors[0]["username"] == "alice"
    assert [item["tweet_id"] for item in thread] == ["1001"]
    assert media["media_id"] == "m1"
    assert media["ocr_text"] is None


def test_create_mcp_server_reports_missing_dependency(tmp_path: Path, fixture_dir: Path) -> None:
    db = _seed(tmp_path, fixture_dir)

    with pytest.raises(OptionalFeatureUnavailable, match="MCP server"):
        create_mcp_server(BookmarkTools(db))

from typer.testing import CliRunner
from xbookmark.cli import app


def test_mcp_cli_explains_missing_dependency(tmp_path: Path, fixture_dir: Path) -> None:
    db = _seed(tmp_path, fixture_dir)
    db.close()
    result = CliRunner().invoke(app, ["mcp", "--data-dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "MCP server is unavailable" in result.output


def test_search_bookmarks_can_exclude_child_documents(tmp_path: Path, fixture_dir: Path) -> None:
    db = _seed(tmp_path, fixture_dir)
    db.upsert_document(
        document_id="ocr:m1",
        parent_tweet_id="1001",
        kind="ocr",
        text="zebracipher only appears in the image",
        provenance={"source": "test"},
        content_hash="ocr-hash",
    )
    tools = BookmarkTools(db)

    with_children = tools.search_bookmarks("zebracipher", include_children=True)
    without_children = tools.search_bookmarks("zebracipher", include_children=False)

    assert [item["tweet_id"] for item in with_children] == ["1001"]
    assert without_children == []
