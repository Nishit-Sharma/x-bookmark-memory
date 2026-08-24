from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource


runner = CliRunner()


def _seed(data_dir: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    db.close()


def test_reindex_explains_missing_search_extra(tmp_path: Path, fixture_dir: Path) -> None:
    _seed(tmp_path, fixture_dir)

    result = runner.invoke(app, ["reindex", "--data-dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "semantic search is unavailable" in result.output


def test_related_explains_missing_search_extra(tmp_path: Path, fixture_dir: Path) -> None:
    _seed(tmp_path, fixture_dir)

    result = runner.invoke(app, ["related", "1001", "--data-dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "semantic search is unavailable" in result.output
