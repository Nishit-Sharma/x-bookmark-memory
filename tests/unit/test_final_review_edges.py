import json
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

import xbookmark.cli as cli
from xbookmark.db import ArchiveDB
from xbookmark.ingest.tweetxvault import TweetxvaultSource, normalize_tweetxvault_record
from xbookmark.models import IndexHit
from xbookmark.search.service import SearchService


def test_ir13_fusion_keeps_sanitized_matched_excerpt(tmp_path):
    text = (
        "intro " * 400
        + "targetneedle https://example.com/?token=CONTEXT_MARKER&keep=yes context after needle "
        + "tail " * 25
    )
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(normalize_tweetxvault_record({"id": "77", "text": text}))
    doc = next(d for d in db.iter_documents() if d.document_id == "tweet:77")

    class Semantic:
        def search(self, query, limit):
            return [
                IndexHit(
                    document_id=doc.document_id,
                    parent_tweet_id=doc.parent_tweet_id,
                    content_hash=doc.content_hash,
                    text=doc.text,
                    dense_rank=1,
                )
            ]

    exact = SearchService(db).search("targetneedle")[0]
    fused = SearchService(db, hybrid_index=Semantic()).search("targetneedle")[0]
    assert "targetneedle" in exact.snippet
    assert "targetneedle" in fused.snippet
    assert "CONTEXT_MARKER" not in exact.snippet + fused.snippet
    assert exact.matched_document_id == fused.matched_document_id
    assert exact.content_hash == fused.content_hash


def test_ir12_failed_refresh_preserves_unchanged_body_date_with_changed_raw_metadata(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "missing.toml"))
    raw = {
        "tweet_id": "77",
        "text": "caption",
        "views": 1,
        "article": {"content_text": "unchangedbodyneedle"},
    }
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(normalize_tweetxvault_record(raw))
    date = "2020-01-01T00:00:00+00:00"
    db.connection.execute("UPDATE documents SET updated_at=? WHERE kind='x_article'", (date,))
    db.connection.commit()
    db.close()
    raw["views"] = 2

    def run(args, **kwargs):
        if "--help" in args:
            return SimpleNamespace(stdout="--limit")
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_text(json.dumps([raw]))
            return SimpleNamespace(stdout="")
        return SimpleNamespace(stdout="", stderr="articles: 1 processed, 0 refreshed, 1 failed")

    source = TweetxvaultSource(executable="fake")
    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    monkeypatch.setattr(cli, "_sync_source", lambda *a: source)
    result = CliRunner().invoke(
        cli.app,
        ["hydrate-articles", "--tweet-id", "77", "--budget", "1", "--data-dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    doc = next(d for d in db.evidence("77")["documents"] if d["kind"] == "x_article")
    assert doc["observed_at"] == date
    assert doc["provenance"]["last_refresh_attempt"]["status"] == "failed"
    assert db.get_bookmark("77")["raw_payload"]["views"] == 2
