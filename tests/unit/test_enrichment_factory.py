from pathlib import Path

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import build_enrichment_coordinator


def test_enrichment_factory_applies_limits_and_keeps_external_vision_off(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    settings = Settings(
        data_dir=tmp_path,
        link_crawl_timeout_seconds=7.5,
        link_max_bytes=1234,
        media_max_bytes=5678,
        transcription_max_seconds=42,
        allow_external_vision=False,
    )

    coordinator = build_enrichment_coordinator(db, settings)

    assert coordinator.data_dir == tmp_path
    assert coordinator.link_extractor.timeout_seconds == 7.5
    assert coordinator.link_extractor.max_bytes == 1234
    assert coordinator.downloader.max_bytes == 5678
    assert coordinator.transcription_max_bytes == 5678
    assert coordinator.transcription_max_seconds == 42
    assert coordinator.vision_processor is None
    db.close()


def test_enrichment_factory_uses_open_archive_directory_over_config_default(tmp_path: Path) -> None:
    archive_dir = tmp_path / "selected"
    archive_dir.mkdir()
    db = ArchiveDB.open(archive_dir / "archive.sqlite3")
    settings = Settings(data_dir=tmp_path / "configured", allow_external_vision=False)

    coordinator = build_enrichment_coordinator(db, settings)

    assert coordinator.data_dir == archive_dir
    assert coordinator.downloader.data_dir == archive_dir
    db.close()
