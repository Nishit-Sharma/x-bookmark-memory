import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.export.backup import create_backup, restore_backup
from xbookmark.paths import ArchivePaths


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_backup_restore_round_trip_verifies_database_media_and_redacts_config(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        'source_adapter = "official_api"\n'
        'x_api_access_token = "do-not-back-up"\n'
        'log_level = "INFO"\n',
        encoding="utf-8",
    )
    paths = ArchivePaths(data_dir=source, config_path=config)
    db = ArchiveDB.open(paths.database)
    db.close()
    media = source / "media" / "sha256" / "aa" / "bb" / ("a" * 64 + ".jpg")
    media.parent.mkdir(parents=True)
    media.write_bytes(b"media-bytes")
    (source / "lancedb").mkdir()
    (source / "lancedb" / "index.bin").write_bytes(b"index")

    backup_path = tmp_path / "backup.tar.gz"
    manifest = create_backup(paths, backup_path)
    restored = tmp_path / "restored"
    restore_backup(backup_path, restored)

    assert manifest.files
    assert _sha(restored / "archive.sqlite3") == _sha(source / "archive.sqlite3")
    assert _sha(restored / media.relative_to(source)) == _sha(media)
    restored_config = (restored / "config" / "config.toml").read_text(encoding="utf-8")
    assert "do-not-back-up" not in restored_config
    assert "REDACTED" in restored_config


def test_restore_rejects_path_traversal_before_writing_destination(tmp_path: Path) -> None:
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../escape")
        payload = b"bad"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    destination = tmp_path / "destination"
    with pytest.raises(ValueError, match="unsafe backup path"):
        restore_backup(archive, destination)

    assert not (tmp_path / "escape").exists()
    assert not destination.exists()


def test_backup_rejects_symlinks_inside_archive_data(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("private external bytes", encoding="utf-8")
    media = source / "media"
    media.mkdir()
    (media / "escape.txt").symlink_to(outside)
    paths = ArchivePaths(data_dir=source, config_path=tmp_path / "missing-config.toml")

    with pytest.raises(ValueError, match="symlink"):
        create_backup(paths, tmp_path / "backup.tar.gz")

    assert not (tmp_path / "backup.tar.gz").exists()
