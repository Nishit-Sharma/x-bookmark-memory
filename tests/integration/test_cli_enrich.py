from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource


def test_enrich_can_queue_without_processing(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    db.close()

    result = CliRunner().invoke(
        app, ["enrich", "--tweet-id", "1001", "--budget", "0", "--data-dir", str(tmp_path)]
    )

    assert result.exit_code == 0
    assert "queued=" in result.output
    assert "claimed=0" in result.output
