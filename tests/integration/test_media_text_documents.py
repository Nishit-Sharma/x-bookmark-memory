from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource


def test_media_ocr_and_transcript_are_separate_search_documents(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    db.store_media_text(
        "m1",
        kind="image_ocr",
        text="Architecture diagram showing a durable event queue",
        provenance={"processor": "tesseract", "version": "5"},
        content_hash="a" * 64,
    )
    db.store_media_text(
        "m1",
        kind="media_transcript",
        text="The speaker explains resumable agent jobs",
        provenance={"processor": "faster-whisper", "model": "small"},
        content_hash="b" * 64,
    )

    media = db.get_media_text("m1")
    documents = {doc.document_id: doc for doc in db.iter_documents()}

    assert media is not None
    assert media["ocr_text"] == "Architecture diagram showing a durable event queue"
    assert media["transcript"] == "The speaker explains resumable agent jobs"
    assert documents["image_ocr:m1"].kind == "image_ocr"
    assert documents["media_transcript:m1"].kind == "media_transcript"
