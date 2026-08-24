from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app


def test_cli_export_backup_restore_and_doctor(tmp_path: Path, fixture_dir: Path) -> None:
    runner = CliRunner()
    data = tmp_path / "data"
    imported = runner.invoke(
        app,
        ["import", "xarchive", str(fixture_dir / "xarchive.json"), "--data-dir", str(data)],
    )
    assert imported.exit_code == 0, imported.output

    jsonl = tmp_path / "bookmarks.jsonl"
    exported = runner.invoke(app, ["export", "jsonl", str(jsonl), "--data-dir", str(data)])
    assert exported.exit_code == 0, exported.output
    assert jsonl.exists()

    markdown = tmp_path / "markdown"
    exported_md = runner.invoke(
        app, ["export", "markdown", str(markdown), "--data-dir", str(data)]
    )
    assert exported_md.exit_code == 0, exported_md.output
    assert len(list(markdown.glob("*.md"))) == 3

    backup = tmp_path / "backup.tar.gz"
    backed_up = runner.invoke(app, ["backup", str(backup), "--data-dir", str(data)])
    assert backed_up.exit_code == 0, backed_up.output
    assert backup.exists()

    restored = tmp_path / "restored"
    restored_result = runner.invoke(
        app, ["restore", str(backup), "--data-dir", str(restored)]
    )
    assert restored_result.exit_code == 0, restored_result.output
    assert (restored / "archive.sqlite3").exists()

    doctor = runner.invoke(app, ["doctor", "--data-dir", str(restored)])
    assert doctor.exit_code == 0, doctor.output
    assert "sqlite" in doctor.output
