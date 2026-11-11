import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from typer.testing import CliRunner

import xbookmark.cli as cli
from xbookmark.db import ArchiveDB
from xbookmark.evidence import redacted
from xbookmark.ingest.tweetxvault import TweetxvaultSource, normalize_tweetxvault_record


def test_ir01_sanitized_window_offsets_and_search_context(tmp_path, monkeypatch):
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "missing.toml"))
    text = "word " * 1599 + "https://example.com/page?token=SYNTHETIC_WINDOW_MARKER&keep=1"
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(normalize_tweetxvault_record({"id": "9903", "text": text}))
    assert db.get_bookmark("9903")["raw_payload"]["text"] == text
    db.close()
    runner = CliRunner()
    for offset in (0, 7995, 8000, 8010, 8024):
        out = runner.invoke(
            cli.app,
            [
                "show",
                "9903",
                "--document-id",
                "tweet:9903",
                "--offset",
                str(offset),
                "--max-chars",
                "8000",
                "--data-dir",
                str(tmp_path),
            ],
        )
        assert out.exit_code == 0, out.output
        assert "SYNTHETIC_WINDOW_MARKER" not in out.stdout
        doc = json.loads(out.stdout)["documents"][0]
        assert doc["offset_basis"] == "sanitized_text"
        assert doc["next_offset"] == offset + len(doc["text"])
    search = runner.invoke(
        cli.app, ["search", "SYNTHETIC_WINDOW_MARKER", "--data-dir", str(tmp_path)]
    )
    assert search.exit_code == 0 and "SYNTHETIC_WINDOW_MARKER" not in search.stdout


@pytest.mark.parametrize("encoding_depth", range(7))
def test_ir01_alias_and_nested_credential_urls(encoding_depth):
    nested = "https://target.example/?token=SECRET_MARKER&section=1"
    for _ in range(encoding_depth):
        nested = quote(nested, safe="")
    value = "https://example.com/?next=" + nested
    assert "SECRET_MARKER" not in redacted(value)
    assert "SECRET_MARKER" not in json.dumps(redacted({"headers": {"X-API-Key": "SECRET_MARKER"}}))
    assert "SECRET_MARKER" not in redacted("https://example.com/?X-Api-Key=SECRET_MARKER")
    assert (
        redacted("https://example.com/docs?section=1#overview")
        == "https://example.com/docs?section=1#overview"
    )


@pytest.mark.parametrize(
    "output,expected",
    [
        ("articles: 1 processed, 0 refreshed, 1 failed", {"77": "failed"}),
        ("articles: 1 processed, 1 refreshed, 0 failed", {"77": "refreshed"}),
        ("unrecognized private upstream diagnostics SECRET_MARKER", {"77": "unknown"}),
        (
            "article 78: failed (SECRET_MARKER)\narticles: 2 processed, 1 refreshed, 1 failed",
            {"77": "refreshed", "78": "failed"},
        ),
        ("articles: 2 processed, 1 refreshed, 1 failed", {"77": "unknown", "78": "unknown"}),
    ],
)
def test_ir12_attempt_outcome_separate_from_unchanged_cached_import(
    tmp_path, monkeypatch, output, expected
):
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    rows = [
        {"tweet_id": i, "text": "caption", "article": {"content_text": "oldarticleneedle"}}
        for i in expected
    ]
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for row in rows:
        db.upsert_source_bookmark(normalize_tweetxvault_record(row))
    db.close()
    source = TweetxvaultSource(executable="fake")

    def run(args, **kw):
        if "--help" in args:
            return SimpleNamespace(stdout="--limit")
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_text(json.dumps(rows))
            return SimpleNamespace(stdout="")
        return SimpleNamespace(stdout="", stderr=output)

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    monkeypatch.setattr(cli, "_sync_source", lambda *a: source)
    args = ["hydrate-articles", "--budget", str(len(expected)), "--data-dir", str(tmp_path)]
    for i in expected:
        args += ["--tweet-id", i]
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "SECRET_MARKER" not in result.output
    receipt = json.loads(result.stdout)
    assert {i: v["status"] for i, v in receipt["refresh_outcomes"].items()} == expected
    assert receipt["freshly_refreshed"] == sorted(
        i for i, v in expected.items() if v == "refreshed"
    )
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for i in expected:
        doc = next(d for d in db.evidence(i)["documents"] if d["kind"] == "x_article")
        assert doc["provenance"]["last_refresh_attempt"]["status"] == expected[i]
        assert doc["text"] == "oldarticleneedle"
    assert (
        db.connection.execute(
            "SELECT COUNT(*) FROM sync_receipts WHERE "
            "json_extract(receipt_json,'$.source')='article_refresh'"
        ).fetchone()[0]
        == 1
    )


def test_ir12_transport_failure_records_uncertain_attempt_without_cached_freshness(
    tmp_path, monkeypatch
):
    import subprocess

    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "missing.toml"))
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        normalize_tweetxvault_record({"tweet_id": "77", "article": {"content_text": "retained"}})
    )
    db.close()
    source = TweetxvaultSource(executable="fake")

    def run(args, **kwargs):
        if "--help" in args:
            return SimpleNamespace(stdout="--limit")
        raise subprocess.TimeoutExpired(args, 60, stderr="SECRET_MARKER")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    monkeypatch.setattr(cli, "_sync_source", lambda *a: source)
    result = CliRunner().invoke(
        cli.app,
        ["hydrate-articles", "--tweet-id", "77", "--budget", "1", "--data-dir", str(tmp_path)],
    )
    assert result.exit_code == 2 and "SECRET_MARKER" not in result.output
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    doc = next(d for d in db.evidence("77")["documents"] if d["kind"] == "x_article")
    assert doc["provenance"]["last_refresh_attempt"]["status"] == "unknown"
    assert doc["text"] == "retained"
    assert db.connection.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 1
