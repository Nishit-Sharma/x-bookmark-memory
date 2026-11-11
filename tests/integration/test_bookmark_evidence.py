import json
from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB
from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink, SourceMedia


def test_show_evidence_reports_sources_and_media_without_raw_payload(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="901",
            canonical_url="https://x.com/designer/status/901",
            text="A collection of teaching assets",
            author=SourceAuthor(author_id="9", username="designer", display_name="Designer"),
            source_adapter="tweetxvault",
            source_revision="200",
            raw_payload={"internal_export_field": "must-not-be-in-compact-evidence"},
            links=(SourceLink(url="https://example.com/collection"),),
            media=(
                SourceMedia(media_id="v1", media_type="video", source_url="https://cdn.test/v1"),
                SourceMedia(media_id="p1", media_type="photo", source_url="https://cdn.test/p1"),
                SourceMedia(media_id="p2", media_type="photo", source_url="https://cdn.test/p2"),
            ),
        )
    )
    db.connection.execute(
        "UPDATE links SET resolved_url=?, extracted_text=? WHERE tweet_id=?",
        ("https://github.com/owner/assets", "omitted linked page text", "901"),
    )
    db.connection.execute(
        "UPDATE media SET download_status='failed', error_state='HTTP 403' WHERE media_id='p1'"
    )
    db.connection.execute(
        "UPDATE media SET download_status='downloaded', local_relative_path=?, ocr_text=? "
        "WHERE media_id='p2'",
        ("media/sha256/fixture.png", "omitted OCR text"),
    )
    db.connection.commit()
    db.upsert_document(
        document_id="linked_page:901:fixture",
        parent_tweet_id="901",
        kind="linked_page",
        text="omitted linked page text",
        content_hash="fixture-content-hash",
        provenance={"url": "https://github.com/owner/assets", "provider": "fixture"},
    )
    db.close()

    result = CliRunner().invoke(
        app, ["show", "901", "--evidence", "--no-thread", "--data-dir", str(tmp_path)]
    )

    assert result.exit_code == 0, result.output
    evidence = json.loads(result.output)
    assert evidence["canonical_url"] == "https://x.com/designer/status/901"
    assert evidence["source_revision"] == "200"
    assert evidence["links"][0]["original_url"] == "https://example.com/collection"
    assert evidence["links"][0]["resolved_url"] == "https://github.com/owner/assets"
    assert evidence["links"][0]["has_extracted_text"] is True
    media = {item["media_id"]: item for item in evidence["media"]}
    assert media["v1"]["media_type"] == "video"
    assert media["v1"]["download_status"] == "pending"
    assert "local_relative_path" not in media["v1"]
    assert media["p1"]["has_error"] is True
    assert "error_state" not in media["p1"]
    assert media["p1"]["has_ocr_text"] is False
    assert "local_relative_path" not in media["p2"]
    assert media["p2"]["has_ocr_text"] is True
    assert {
        "document_id": "linked_page:901:fixture",
        "kind": "linked_page",
        "active": True,
        "content_hash": "fixture-content-hash",
        "provenance": {"url": "https://github.com/owner/assets", "provider": "fixture"},
    } in evidence["documents"]
    assert "raw_payload" not in evidence
    assert "must-not-be-in-compact-evidence" not in result.output
    assert "omitted linked page text" not in result.output
    assert "omitted OCR text" not in result.output

    original = CliRunner().invoke(
        app, ["show", "901", "--raw", "--no-thread", "--data-dir", str(tmp_path)]
    )
    assert json.loads(original.output)["raw_payload"] == {
        "internal_export_field": "must-not-be-in-compact-evidence"
    }


def test_show_evidence_missing_bookmark_keeps_not_found_exit(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.close()

    result = CliRunner().invoke(app, ["show", "missing", "--evidence", "--data-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert result.output == ""
