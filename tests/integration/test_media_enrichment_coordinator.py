from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.enrich.ocr import OCRResult
from xbookmark.models import SourceAuthor, SourceBookmark, SourceMedia


class FakeOCR:
    def process(self, path: Path) -> OCRResult:
        assert path.read_bytes() == b"image fixture"
        return OCRResult(text="Visible architecture labels", engine="fake-ocr", version="1")


def test_downloaded_image_queues_and_stores_ocr_document(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    source.write_bytes(b"image fixture")
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    bookmark = SourceBookmark(
        tweet_id="image-tweet",
        canonical_url="https://x.com/alice/status/image-tweet",
        text="diagram",
        author=SourceAuthor(author_id="a", username="alice", display_name="Alice"),
        media=(
            SourceMedia(
                media_id="image-1",
                media_type="photo",
                source_url="https://pbs.twimg.com/media/image.png",
                local_source_path=str(source),
            ),
        ),
        raw_payload={"id": "image-tweet"},
        source_adapter="fixture",
    )
    db.upsert_source_bookmark(bookmark)
    coordinator = EnrichmentCoordinator(db, tmp_path, ocr_processor=FakeOCR())

    coordinator.enqueue_all()
    coordinator.process(budget=10)
    coordinator.process(budget=10)

    media = db.get_media_text("image-1")
    docs = {doc.document_id: doc for doc in db.iter_documents()}
    assert media is not None
    assert media["ocr_text"] == "Visible architecture labels"
    assert docs["image_ocr:image-1"].text == "Visible architecture labels"
