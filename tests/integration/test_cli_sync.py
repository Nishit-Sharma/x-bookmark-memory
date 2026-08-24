import json
from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB


def test_sync_uses_tweetxvault_export_and_skips_unchanged_export(tmp_path: Path, monkeypatch) -> None:
    export = tmp_path / "tweetxvault.json"
    export.write_text(
        json.dumps(
            [
                {
                    "tweet_id": "701",
                    "text": "sync me",
                    "author_id": "7",
                    "author_username": "syncer",
                    "author_display_name": "Sync User",
                    "added_at": "2026-08-24T12:00:00Z",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", str(export))

    runner = CliRunner()
    first = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(tmp_path / "data")],
    )
    second = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(tmp_path / "data")],
    )

    assert first.exit_code == 0, first.output
    assert "inserted=1" in first.output
    assert second.exit_code == 0, second.output
    assert "inserted=0" in second.output
    db = ArchiveDB.open(tmp_path / "data" / "archive.sqlite3")
    assert db.count("bookmarks") == 1
    db.close()


def test_import_scrollmark_command(tmp_path: Path, fixture_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["import", "scrollmark", str(fixture_dir / "scrollmark.json"), "--data-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "inserted=1" in result.output
