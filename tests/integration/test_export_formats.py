import json
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.export.jsonl import export_jsonl, portable_bookmark
from xbookmark.export.markdown import export_markdown
from xbookmark.ingest.xarchive import XArchiveSource


def test_jsonl_and_markdown_exports_include_normalized_bookmark_data(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    jsonl_path = export_jsonl(db, tmp_path / "bookmarks.jsonl")
    markdown_dir = export_markdown(db, tmp_path / "markdown")

    rows = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert rows[0]["tweet_id"]
    assert rows[0]["source_adapter"] == "xarchive"
    assert "raw_payload" in rows[0]
    files = sorted(markdown_dir.glob("*.md"))
    assert len(files) == 3
    assert any("alice" in file.read_text(encoding="utf-8").lower() for file in files)
    db.close()


def test_portable_export_recursively_redacts_secrets() -> None:
    detail = {
        "raw_payload": {
            "auth_token": "secret",
            "nested": {
                "url": "https://example.com/file?x=1&X-Amz-Signature=secret",
                "password": "secret",
            },
        },
        "media": [],
    }

    exported = portable_bookmark(detail)

    assert exported["raw_payload"]["auth_token"] == "[redacted]"
    assert exported["raw_payload"]["nested"]["password"] == "[redacted]"
    assert exported["raw_payload"]["nested"]["url"] == "https://example.com/file?x=1"
