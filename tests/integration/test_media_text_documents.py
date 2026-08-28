from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.models import SearchQuery, SourceAuthor, SourceBookmark, SourceMedia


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


def test_static_image_alt_text_is_persisted_and_indexed_with_provenance(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    bookmark = SourceBookmark(
        tweet_id="alt-text",
        canonical_url="https://x.com/alice/status/alt-text",
        text="",
        author=SourceAuthor(author_id="a", username="alice", display_name="Alice"),
        media=(
            SourceMedia(
                media_id="photo-1",
                media_type="photo",
                source_url="https://pbs.twimg.com/media/photo.jpg",
                alt_text="A blue navigation sidebar",
            ),
            SourceMedia(
                media_id="gif-1",
                media_type="animated_gif",
                source_url="https://pbs.twimg.com/tweet_video_thumb/gif.jpg",
                alt_text="Animated loading indicator",
            ),
            SourceMedia(
                media_id="mime-image",
                media_type="unknown",
                mime_type="image/png",
                source_url="https://pbs.twimg.com/media/unknown",
                alt_text="A MIME-classified static image",
            ),
            SourceMedia(
                media_id="mime-gif",
                media_type="unknown",
                mime_type="image/gif",
                source_url="https://pbs.twimg.com/media/animated",
                alt_text="A MIME-classified animated image",
            ),
        ),
        raw_payload={"tweet_id": "alt-text"},
        source_adapter="tweetxvault",
        source_revision="1",
    )

    legacy_bookmark = bookmark.model_copy(
        update={
            "media": tuple(media.model_copy(update={"alt_text": None}) for media in bookmark.media)
        }
    )
    db.upsert_source_bookmark(legacy_bookmark)
    result = db.upsert_source_bookmark(bookmark)
    documents = {document.document_id: document for document in db.iter_documents()}
    photo = db.get_media("photo-1")

    assert result.updated is True
    assert photo is not None
    assert photo["alt_text"] == "A blue navigation sidebar"
    assert documents["image_alt_text:photo-1"].text == "A blue navigation sidebar"
    assert documents["image_alt_text:photo-1"].provenance["media_id"] == "photo-1"
    assert documents["image_alt_text:mime-image"].text == "A MIME-classified static image"
    assert "image_alt_text:gif-1" not in documents
    assert "image_alt_text:mime-gif" not in documents
    assert db.search(SearchQuery(text="navigation sidebar"), limit=1)[0].matched_document_kind == (
        "image_alt_text"
    )


def test_existing_archive_migrates_media_alt_text_column(tmp_path: Path) -> None:
    path = tmp_path / "archive.sqlite3"
    db = ArchiveDB.open(path)
    db.connection.execute("ALTER TABLE media DROP COLUMN alt_text")
    db.close()

    migrated = ArchiveDB.open(path)

    assert "alt_text" in {
        str(row["name"]) for row in migrated.connection.execute("PRAGMA table_info(media)")
    }
