"""Synthetic boundaries where new author threads meet schema-2 evidence lifecycle."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from typer.testing import CliRunner

from xbookmark.author_threads import _live_thread, inspect_author_thread
from xbookmark.cli import app
from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.models import SourceAuthor, SourceBookmark


def seed(db, *, author="author", text="root"):
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="100",
            canonical_url="https://x.com/i/status/100",
            text=text,
            author=SourceAuthor(author_id=author, username="a", display_name="A"),
            raw_payload={"text": text},
            source_adapter="tweetxvault",
        )
    )
    return db.get_bookmark("100")


def fetched():
    from datetime import UTC, datetime

    from xbookmark.author_threads import VERSION

    return {
        "version": VERSION,
        "root_tweet_id": "100",
        "author_id": "author",
        "fetched_at": datetime.now(UTC).isoformat(),
        "status": "observed",
        "exhaustive": False,
        "posts": [
            {
                "tweet_id": "101",
                "text": "reply" * 100,
                "links": [],
                "canonical_url": "https://x.com/i/status/101",
            }
        ],
    }


def test_inactive_cache_not_returned_and_same_content_reactivation_is_dirty(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    detail = seed(db)
    settings = Settings(source_adapter="tweetxvault")
    with patch("xbookmark.author_threads._live_thread", new=AsyncMock(return_value=fetched())):
        inspect_author_thread(db, detail, settings)
    db.connection.execute("UPDATE documents SET active=0, dirty=0 WHERE kind='author_thread'")
    db.connection.commit()
    assert inspect_author_thread(db, detail, settings, offline=True)["posts"] == []
    with patch("xbookmark.author_threads._live_thread", new=AsyncMock(return_value=fetched())):
        inspect_author_thread(db, detail, settings)
    row = db.connection.execute(
        "SELECT active,dirty FROM documents WHERE kind='author_thread'"
    ).fetchone()
    assert tuple(row) == (1, 1)
    changed = seed(db, author="different", text="changed")
    assert inspect_author_thread(db, changed, settings, offline=True)["posts"] == []
    db.close()


def test_active_but_wrong_input_or_author_cache_is_not_current(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    detail = seed(db)
    settings = Settings(source_adapter="tweetxvault")
    with patch("xbookmark.author_threads._live_thread", new=AsyncMock(return_value=fetched())):
        inspect_author_thread(db, detail, settings)
    for changed in (
        {**detail, "raw_payload": {"changed": True}},
        {**detail, "author": {"author_id": "different"}},
    ):
        assert inspect_author_thread(db, changed, settings, offline=True)["posts"] == []
    db.close()


def test_thread_reader_uses_isolated_checked_child(tmp_path):
    import subprocess

    result = fetched()
    completed = subprocess.CompletedProcess([], 0, json.dumps(result), "")
    with patch("xbookmark.author_threads.subprocess.run", return_value=completed) as run:
        received = asyncio.run(
            _live_thread("100", "author", Settings(tweetxvault_source_runtime=tmp_path))
        )
    assert received == result
    args = run.call_args.args[0]
    assert args[1:4] == ["-I", "-S", "-B"]
    assert args[7:11] == ["thread", "read", "100", "author"]
    assert run.call_args.kwargs["timeout"] <= 90


def test_thread_reader_refuses_child_failure_without_direct_fallback(tmp_path):
    import subprocess

    import pytest

    from xbookmark.author_threads import ThreadSourceUnavailable

    with (
        patch(
            "xbookmark.author_threads.subprocess.run",
            side_effect=subprocess.CalledProcessError(2, []),
        ),
        patch("xbookmark.author_threads.import_module") as imports,
    ):
        with pytest.raises(ThreadSourceUnavailable, match="isolated_thread_read_failed"):
            asyncio.run(_live_thread("100", "a", Settings(tweetxvault_source_runtime=tmp_path)))
        imports.assert_not_called()


def test_sidecar_thread_dispatch_bounded_arguments_and_fake_provider(tmp_path):
    import pytest

    import xbookmark.source_runtime as runtime

    original = runtime.runpy.run_path
    calls = []

    def reader(path):
        module = original(path)

        async def live(root, author, settings):
            calls.append((root, author, settings.tweetxvault_timeout_seconds))
            return fetched()

        module["_live_thread"] = live
        return module

    with (
        patch.object(runtime.runpy, "run_path", side_effect=reader),
        patch("builtins.print") as output,
    ):
        runtime.dispatch(tmp_path, ["thread", "read", "100", "author", "--timeout", "10"])
    assert calls == [("100", "author", 10)]
    assert json.loads(output.call_args.args[0])["posts"]
    for tail in (
        ["--timeout", "91"],
        ["--timeout", "nan"],
        ["--timeout", "1", "--max-pages", "999"],
    ):
        with pytest.raises(RuntimeError):
            runtime.check_args(["thread", "read", "100", "author", *tail])


def test_bounded_show_does_not_leak_thread_bodies_through_provenance(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    detail = seed(db, text="root" * 100)
    with patch("xbookmark.author_threads._live_thread", new=AsyncMock(return_value=fetched())):
        inspect_author_thread(db, detail, Settings(source_adapter="tweetxvault"))
    db.close()
    for flag in ([], ["--evidence"]):
        result = CliRunner().invoke(
            app,
            ["show", "100", "--offline", "--max-chars", "7", "--data-dir", str(tmp_path), *flag],
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert "reply" * 10 not in result.output
        assert sum(len(p["text"]) for p in payload["author_thread"]["posts"]) <= 7
        assert len(payload.get("text", "")) <= 7
        for doc in payload["documents"]:
            assert "posts" not in doc["provenance"]


def test_legacy_installer_only_routes_to_guarded_installer():
    text = (Path(__file__).parents[2] / "scripts/install-local.sh").read_text()
    assert 'exec "$ROOT/scripts/install-agent.sh" "$@"' in text
    assert "pip install" not in text


def test_same_raw_author_identity_reconciliation_invalidates_thread(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    detail = seed(db)
    with patch("xbookmark.author_threads._live_thread", new=AsyncMock(return_value=fetched())):
        inspect_author_thread(db, detail, Settings(source_adapter="tweetxvault"))
    updated = seed(db, author="corrected-author")
    assert updated["author"]["author_id"] == "corrected-author"
    assert inspect_author_thread(db, updated, Settings(), offline=True)["posts"] == []
    assert db.connection.execute("SELECT COUNT(*) FROM raw_records").fetchone()[0] == 1
    db.close()
