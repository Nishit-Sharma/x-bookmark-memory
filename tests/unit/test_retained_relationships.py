"""Focal relationship fields from retained public-export shape; no real corpus."""

import json
from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.ingest.tweetxvault import normalize_tweetxvault_record


@pytest.mark.parametrize("serialized", [False, True])
def test_retained_focal_legacy_relationships_are_normalized(serialized):
    payload = {
        "rest_id": "77",
        "legacy": {
            "conversation_id_str": "70",
            "in_reply_to_status_id_str": "76",
            "quoted_status_id_str": "50",
        },
        "quoted_status_result": {
            "result": {
                "rest_id": "50",
                "legacy": {"conversation_id_str": "40", "in_reply_to_status_id_str": "49"},
            }
        },
    }
    raw = {
        "tweet_id": "77",
        "text": "saved focal post",
        "raw_json": json.dumps(payload) if serialized else payload,
    }
    row = normalize_tweetxvault_record(raw)
    assert (row.conversation_id, row.in_reply_to_tweet_id, row.quoted_tweet_id) == (
        "70",
        "76",
        "50",
    )
    assert row.raw_payload == raw


def test_explicit_relationships_win_over_retained_fallback():
    raw = {
        "tweet_id": "77",
        "conversation_id": "top-c",
        "in_reply_to_tweet_id": "top-r",
        "quoted_tweet_id": "top-q",
        "raw_json": {
            "rest_id": "77",
            "legacy": {
                "conversation_id_str": "nested-c",
                "in_reply_to_status_id_str": "nested-r",
                "quoted_status_id_str": "nested-q",
            },
        },
    }
    row = normalize_tweetxvault_record(raw)
    assert (row.conversation_id, row.in_reply_to_tweet_id, row.quoted_tweet_id) == (
        "top-c",
        "top-r",
        "top-q",
    )


@pytest.mark.parametrize(
    "raw_json",
    [
        {"rest_id": "other", "legacy": {"conversation_id_str": "wrong"}},
        {"quoted_status_result": {"result": {"legacy": {"conversation_id_str": "wrong"}}}},
        "invalid-json",
    ],
)
def test_unrelated_or_malformed_raw_does_not_supply_focal_relationships(raw_json):
    row = normalize_tweetxvault_record({"tweet_id": "77", "raw_json": raw_json})
    assert row.conversation_id is None
    assert row.in_reply_to_tweet_id is None
    assert row.quoted_tweet_id is None


def test_same_raw_snapshot_can_reconcile_previously_missing_reply_and_quote(tmp_path: Path):
    raw = {
        "tweet_id": "77",
        "text": "post",
        "conversation_id": "70",
        "raw_json": {
            "rest_id": "77",
            "legacy": {
                "conversation_id_str": "70",
                "in_reply_to_status_id_str": "76",
                "quoted_status_id_str": "50",
            },
        },
    }
    row = normalize_tweetxvault_record(raw)
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        row.model_copy(update={"in_reply_to_tweet_id": None, "quoted_tweet_id": None})
    )
    result = db.upsert_source_bookmark(row)
    assert result.updated
    actual = db.connection.execute(
        "SELECT in_reply_to_tweet_id,quoted_tweet_id FROM bookmarks WHERE tweet_id=?", ("77",)
    ).fetchone()
    assert tuple(actual) == ("76", "50")


def test_bounded_evidence_exposes_known_relationships_without_claiming_source_read(tmp_path):
    raw = {
        "tweet_id": "77",
        "raw_json": {
            "rest_id": "77",
            "legacy": {
                "conversation_id_str": "70",
                "in_reply_to_status_id_str": "76",
                "quoted_status_id_str": "50",
            },
        },
    }
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(normalize_tweetxvault_record(raw))
    evidence = db.evidence("77")
    assert evidence["relationships"] == {
        "conversation_id": "70",
        "in_reply_to_tweet_id": "76",
        "quoted_tweet_id": "50",
        "scope": "known retained IDs; related content not implied read",
    }
    assert db.get_bookmark("77")["in_reply_to_tweet_id"] == "76"
    assert evidence["source_read_status"] == "not_opened"


@pytest.mark.parametrize("old_version", ["5", "6"])
def test_older_normalization_checkpoint_replays_unchanged_export(tmp_path, old_version):
    import hashlib

    from xbookmark.ingest.tweetxvault import TweetxvaultSource
    from xbookmark.models import SourceCursor

    raw = [
        {
            "tweet_id": "77",
            "text": "post",
            "raw_json": {"rest_id": "77", "legacy": {"conversation_id_str": "70"}},
        }
    ]
    path = tmp_path / "bookmarks.json"
    path.write_text(json.dumps(raw))
    digest = hashlib.sha256(
        json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    source = TweetxvaultSource(export_path=path)
    rows = list(source.iter_bookmarks(SourceCursor(value=old_version + ":" + digest)))
    assert len(rows) == 1 and rows[0].conversation_id == "70"
    assert source.checkpoint().value != old_version + ":" + digest
    assert list(source.iter_bookmarks(source.checkpoint())) == []


@pytest.mark.parametrize("identity_location", ["root", "legacy"])
def test_every_focal_identity_must_agree_even_when_rest_id_matches(identity_location):
    payload = {"rest_id": "77", "legacy": {"conversation_id_str": "70"}}
    target = payload if identity_location == "root" else payload["legacy"]
    target["id_str"] = "88"
    raw = {"tweet_id": "77", "raw_json": payload, "quoted_tweet_id": "explicit"}
    row = normalize_tweetxvault_record(raw)
    assert row.conversation_id is None
    assert row.quoted_tweet_id == "explicit"
    assert row.raw_payload == raw


@pytest.mark.parametrize(
    "value", [{"not": "an id"}, ["70"], True, False, "", " \t", 7.5, 0, -1, None]
)
def test_invalid_fallback_values_cannot_supply_relationship_ids(value, tmp_path):
    from xbookmark.enrich.threads import build_thread_document

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for tweet_id in ("77", "78"):
        row = normalize_tweetxvault_record(
            {
                "tweet_id": tweet_id,
                "text": f"post {tweet_id}",
                "raw_json": {
                    "rest_id": tweet_id,
                    "legacy": {
                        "conversation_id_str": value,
                        "in_reply_to_status_id_str": value,
                        "quoted_status_id_str": value,
                    },
                },
            }
        )
        assert (row.conversation_id, row.in_reply_to_tweet_id, row.quoted_tweet_id) == (
            None,
            None,
            None,
        )
        db.upsert_source_bookmark(row)
    assert [post["tweet_id"] for post in db.get_thread("77")] == ["77"]
    document_id = build_thread_document(db, "77")
    document = db.connection.execute(
        "SELECT text,provenance_json FROM documents WHERE document_id=?", (document_id,)
    ).fetchone()
    assert "post 78" not in document["text"]
    metadata = json.loads(document["provenance_json"])
    assert metadata["tweet_ids"] == ["77"]
    assert metadata["full_source_verified"] is False


@pytest.mark.parametrize("value,expected", [(70, "70"), ("70", "70"), (" 70 ", "70")])
def test_valid_fallback_scalars_and_unrelated_quote_identity_are_preserved(value, expected):
    raw = {
        "tweet_id": "77",
        "raw_json": {
            "rest_id": "77",
            "id_str": "77",
            "legacy": {
                "id_str": "77",
                "conversation_id_str": value,
                "in_reply_to_status_id_str": value,
                "quoted_status_id_str": value,
            },
            "quoted_status_result": {"result": {"rest_id": "999", "id_str": "888"}},
        },
    }
    row = normalize_tweetxvault_record(raw)
    assert (row.conversation_id, row.in_reply_to_tweet_id, row.quoted_tweet_id) == (
        expected,
        expected,
        expected,
    )
    assert row.raw_payload == raw
