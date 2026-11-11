import json
import sqlite3
from pathlib import Path

import httpx
from typer.testing import CliRunner

import xbookmark.cli as cli
from xbookmark.db import ArchiveDB
from xbookmark.ingest.official_api import OfficialXAPISource
from xbookmark.ingest.tweetxvault import TweetxvaultSource


def test_status_is_read_only_and_legacy_open_refuses_migration(tmp_path: Path):
    root = tmp_path / "not-created"
    result = CliRunner().invoke(cli.app, ["status", "--data-dir", str(root)])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["archive"] == "missing"
    assert not root.exists()
    root.mkdir()
    path = root / "archive.sqlite3"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE bookmarks(tweet_id TEXT)")
    before = path.read_bytes()
    result = CliRunner().invoke(cli.app, ["search", "", "--data-dir", str(root)])
    assert result.exit_code != 0
    assert path.read_bytes() == before
    with sqlite3.connect(path) as c:
        assert not c.execute("SELECT name FROM sqlite_master WHERE name='documents'").fetchone()


def test_recall_receipt_does_not_claim_remote_or_source_completeness(tmp_path: Path, monkeypatch):
    export = tmp_path / "fixture.json"
    export.write_text(
        json.dumps([{"id": "1", "text": "needle", "urls": [{"url": "https://example.com/a"}]}])
    )
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", str(export))
    monkeypatch.setattr(cli, "_hybrid_if_available", lambda db: None)
    monkeypatch.setattr(cli, "_visual_if_available", lambda db: None)
    runner = CliRunner()
    for _ in range(2):
        result = runner.invoke(
            cli.app, ["recall", "needle", "--data-dir", str(tmp_path / "archive")]
        )
        assert result.exit_code == 0, result.output
        receipt = next(
            line.removeprefix("receipt: ")
            for line in result.stderr.splitlines()
            if line.startswith("receipt: ")
        )
        receipt = json.loads(receipt)
        assert receipt["mode"] == "export_file"
        assert receipt["remote_coverage"] == receipt["previous_boundary_reached"] == "unknown"
        assert receipt["agent_read_status"] == "not_opened"
    db = ArchiveDB.open(tmp_path / "archive/archive.sqlite3")
    assert db.count("jobs") >= 1
    assert not [d for d in db.iter_documents() if d.kind == "linked_page"]


def test_bounded_upstream_sync_has_capability_gate_and_sanitized_receipt(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace

    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_text("[]")
        return SimpleNamespace(
            stdout="--backfill --limit --skip-embed"
            if "--help" in args
            else "bookmarks head: page 1, stop=limit\nprivate_token=synthetic"
        )

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    source = TweetxvaultSource(executable="fixture")
    assert list(source.iter_bookmarks(None)) == []
    assert "--backfill" in calls[1]
    assert calls[1][calls[1].index("--limit") + 1] == "5"
    assert source.receipt["stop_reason"] == "limit"
    assert source.receipt["previous_boundary_reached"] == "unknown"
    assert "synthetic" not in str(source.receipt)


def test_official_api_retries_429_and_rejects_repeated_cursor():
    calls, delays = [], []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": str(len(calls)), "text": "short", "note_tweet": {"text": "long needle"}}
                ],
                "meta": {"next_token": "same"},
            },
        )

    source = OfficialXAPISource(
        user_id="u",
        access_token="synthetic",
        client=httpx.Client(base_url="https://example.com", transport=httpx.MockTransport(handler)),
        sleep=delays.append,
    )
    import pytest

    with pytest.raises(ValueError, match="repeated pagination"):
        list(source.iter_bookmarks(None))
    assert delays == [1]
    assert len(calls) == 3


def test_retry_exhaustion_needs_explicit_request_and_errors_are_redacted(tmp_path: Path):
    from xbookmark.jobs.queue import JobQueue
    from xbookmark.jobs.worker import JobWorker

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)
    queue.enqueue("fixture", "fixture", {"tweet_id": "1"})

    def fail(payload):
        raise ValueError("https://example.com/?token=synthetic")

    JobWorker(queue, {"fixture": fail}).run(limit=1)
    assert queue.get(1).status == "failed"
    assert queue.get(1).error_message == "ValueError"
    assert not queue.enqueue("fixture", "fixture", {"tweet_id": "1"})
    assert queue.retry_failed(["other"]) == 0
    assert queue.retry_failed(["1"]) == 1


def test_selected_enrichment_does_not_claim_other_bookmarks(tmp_path: Path, monkeypatch):
    from xbookmark.enrich.coordinator import EnrichmentCoordinator
    from xbookmark.enrich.links import LinkExtractor
    from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    author = SourceAuthor(author_id="u", username="u", display_name="U")
    for i in (1, 2):
        db.upsert_source_bookmark(
            SourceBookmark(
                tweet_id=str(i),
                canonical_url=f"https://x.com/u/status/{i}",
                text="caption",
                author=author,
                raw_payload={"id": str(i)},
                links=(SourceLink(url=f"https://example.com/{i}"),),
            )
        )
    c = EnrichmentCoordinator(db, tmp_path)
    c.enqueue_all()
    db.close()
    seen = []

    def extract(self, url):
        seen.append(url)
        return self.extract_bytes(url, b"<main>Selected source evidence</main>")

    monkeypatch.setattr(LinkExtractor, "extract", extract)
    result = CliRunner().invoke(
        cli.app, ["enrich", "--tweet-id", "1", "--budget", "10", "--data-dir", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert seen == ["https://example.com/1"]
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    assert db.list_links("2")[0]["evidence_status"] == "not_attempted"


def test_show_and_markdown_redact_source_secrets(tmp_path: Path):
    from xbookmark.export.markdown import export_markdown
    from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="1",
            canonical_url="https://x.com/u/status/1",
            text="post",
            author=SourceAuthor(author_id="u", username="u", display_name="U"),
            raw_payload={"cookie": "synthetic_cookie"},
            links=(SourceLink(url="https://example.com/a?token=synthetic_token"),),
        )
    )
    export_markdown(db, tmp_path / "notes")
    db.close()
    assert "synthetic_token" not in (tmp_path / "notes/1.md").read_text()
    result = CliRunner().invoke(cli.app, ["show", "1", "--data-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "synthetic_token" not in result.output
    assert "synthetic_cookie" not in result.output
    assert json.loads(result.stdout)["source_read_status"] == "not_opened"


def test_retry_after_is_stored_as_a_future_queue_time(tmp_path: Path):
    from datetime import UTC, datetime

    from xbookmark.enrich.links import RetryableExtractionError
    from xbookmark.jobs.queue import JobQueue

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)
    queue.enqueue("rate", "fixture", {"tweet_id": "1"})
    job = queue.claim(limit=1)[0]
    queue.fail(job.id, RetryableExtractionError(120))
    delta = datetime.fromisoformat(queue.get(job.id).available_at) - datetime.now(UTC)
    assert 115 < delta.total_seconds() <= 120


def test_relative_archive_path_reopens(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = CliRunner().invoke(cli.app, ["init", "--data-dir", "relative"])
    second = CliRunner().invoke(cli.app, ["search", "", "--data-dir", "relative"])
    assert first.exit_code == second.exit_code == 0


def test_selected_article_hydration_runs_full_cli_flow_without_collection_sync(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace

    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_text(
                json.dumps(
                    [
                        {
                            "id": "123",
                            "text": "saved article",
                            "article": {
                                "title": "Fixture",
                                "content_text": "Previously missing hydrate needle",
                            },
                        },
                        {"id": "999", "text": "unselected data"},
                    ]
                )
            )
        return SimpleNamespace(stdout="--limit" if "--help" in args else "")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    monkeypatch.setattr(
        cli, "_sync_source", lambda settings, name: TweetxvaultSource(executable="fixture")
    )
    monkeypatch.setattr(cli, "_hybrid_if_available", lambda db: None)
    monkeypatch.setattr(cli, "_visual_if_available", lambda db: None)
    root = tmp_path / "archive"
    runner = CliRunner()
    result = runner.invoke(
        cli.app, ["hydrate-articles", "--tweet-id", "123", "--budget", "1", "--data-dir", str(root)]
    )
    assert result.exit_code == 0, result.output
    assert calls[1] == ["fixture", "articles", "refresh", "123", "--limit", "1"]
    assert not any("sync" in call or "--all" in call for call in calls)
    result = runner.invoke(cli.app, ["search", "hydrate needle", "--data-dir", str(root)])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["matched_document_kind"] == "x_article"
    result = runner.invoke(
        cli.app, ["show", "123", "--document-id", "x_article:123", "--data-dir", str(root)]
    )
    assert result.exit_code == 0
    evidence = json.loads(result.stdout)
    assert evidence["documents"][0]["provenance"]["evidence_status"] == "partial"
    assert evidence["source_read_status"] == "not_opened"
    db = ArchiveDB.open(root / "archive.sqlite3")
    assert db.count("bookmarks") == 1
    assert db.get_source_checkpoint("tweetxvault") is None


def test_text_only_retrieval_leaves_optional_models_unloaded(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    monkeypatch.setattr(
        cli, "_hybrid", lambda db: (_ for _ in ()).throw(AssertionError("model should not load"))
    )
    monkeypatch.setattr(
        cli, "_visual", lambda db: (_ for _ in ()).throw(AssertionError("model should not load"))
    )
    assert cli._hybrid_if_available(db) is None
    assert cli._visual_if_available(db) is None
