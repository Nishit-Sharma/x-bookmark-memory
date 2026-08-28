from pathlib import Path

from typer.testing import CliRunner

import xbookmark.cli as cli
from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.enrich.ocr import OCRResult
from xbookmark.index.visual import VisualImageRecord
from xbookmark.models import DocumentRecord, SourceAuthor, SourceBookmark, SourceMedia


class FakeOCR:
    def process(self, path: Path) -> OCRResult:
        return OCRResult(
            text=f"visible text from {path.read_text()}",
            engine="fixture-ocr",
            version="1",
        )


class RecordingVisualIndex:
    def __init__(self) -> None:
        self.records: dict[str, VisualImageRecord] = {}

    def index_images(self, images: list[VisualImageRecord]) -> int:
        pending = [image for image in images if self.records.get(image.media_id) != image]
        self.records.update({image.media_id: image for image in pending})
        return len(pending)

    def indexed_media_ids(self) -> set[str]:
        return set(self.records)


class RecordingDocumentIndex:
    def __init__(self) -> None:
        self.documents: list[DocumentRecord] = []

    def index_documents(self, documents: list[DocumentRecord]) -> int:
        self.documents.extend(documents)
        return len(documents)


def _seed(db: ArchiveDB, root: Path, *, missing_photo: bool = False) -> Path:
    photo = root / "photo.png"
    if not missing_photo:
        photo.write_text("diagram")
    video = root / "video.mp4"
    video.write_bytes(b"video")
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="mixed",
            canonical_url="https://x.com/alice/status/mixed",
            text="",
            author=SourceAuthor(author_id="a", username="alice", display_name="Alice"),
            media=(
                SourceMedia(
                    media_id="photo-1",
                    media_type="photo",
                    source_url="https://pbs.twimg.com/media/photo.png",
                    alt_text="A labeled system diagram",
                    local_source_path=str(photo),
                ),
                SourceMedia(
                    media_id="video-1",
                    media_type="video",
                    source_url="https://video.twimg.com/video.mp4",
                    local_source_path=str(video),
                ),
            ),
            raw_payload={"id": "mixed"},
            source_adapter="fixture",
        )
    )
    return photo


def test_static_image_foreground_run_downloads_ocrs_indexes_and_resumes(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    _seed(db, tmp_path)
    visual = RecordingVisualIndex()
    text = RecordingDocumentIndex()
    coordinator = EnrichmentCoordinator(db, tmp_path, ocr_processor=FakeOCR())

    first = coordinator.process_static_images(
        budget=10,
        visual_index=visual,
        document_index=text,
    )
    second = coordinator.process_static_images(
        budget=10,
        visual_index=visual,
        document_index=text,
    )

    assert first.queued == 1
    assert first.claimed == 2
    assert first.completed == 2
    assert first.failed == 0
    assert first.coverage.complete
    assert first.coverage.eligible == first.coverage.downloaded == first.coverage.indexed == 1
    assert {record.media_id for record in visual.records.values()} == {"photo-1"}
    assert {document.document_id for document in text.documents} >= {
        "image_alt_text:photo-1",
        "image_ocr:photo-1",
    }
    assert second.queued == second.claimed == second.text_indexed == 0
    assert second.coverage.complete
    kinds = {str(row["kind"]) for row in db.connection.execute("SELECT kind FROM jobs")}
    assert kinds == {"static-image-download", "ocr"}


def test_incomplete_visual_coverage_resumes_after_download_failure(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    photo = _seed(db, tmp_path, missing_photo=True)
    visual = RecordingVisualIndex()
    coordinator = EnrichmentCoordinator(db, tmp_path, ocr_processor=FakeOCR())

    failed = coordinator.process_static_images(budget=10, visual_index=visual)
    photo.write_text("recovered")
    resumed = coordinator.process_static_images(budget=10, visual_index=visual)

    assert failed.failed == 1
    assert not failed.coverage.complete
    assert failed.coverage.eligible == 1
    assert failed.coverage.downloaded == failed.coverage.indexed == 0
    assert resumed.failed == 0
    assert resumed.coverage.complete
    assert resumed.coverage.downloaded == resumed.coverage.indexed == 1


def test_process_images_cli_reports_visual_coverage(tmp_path: Path, monkeypatch) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    _seed(db, tmp_path)
    db.close()
    visual = RecordingVisualIndex()
    monkeypatch.setattr(cli, "_visual", lambda _db: visual)
    monkeypatch.setattr(cli, "_hybrid_if_available", lambda _db: None)
    monkeypatch.setattr(
        cli,
        "build_enrichment_coordinator",
        lambda archive, _settings: EnrichmentCoordinator(
            archive,
            tmp_path,
            ocr_processor=FakeOCR(),
        ),
    )

    result = CliRunner().invoke(
        cli.app,
        ["process-images", "--budget", "10", "--data-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "failed=0" in result.output
    assert "text_indexed=0" in result.output
    assert "visual_coverage=complete eligible=1 downloaded=1 indexed=1" in result.output
