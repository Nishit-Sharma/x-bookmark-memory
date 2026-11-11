from types import SimpleNamespace

import pytest

from xbookmark.ingest.tweetxvault import TweetxvaultSource
from xbookmark.source_runtime import check_args, seal, verify


@pytest.mark.parametrize(
    "args",
    [
        ["embed"],
        ["sync", "bookmarks", "--limit", "5"],
        [
            "sync",
            "bookmarks",
            "--backfill",
            "--skip-enrich",
            "--skip-articles",
            "--skip-media",
            "--skip-unfurl",
            "--skip-threads",
            "--limit",
            "5",
            "--limit",
            "999",
        ],
        ["articles", "refresh", "--all", "--limit", "1"],
        ["articles", "refresh", "1", "--limit", "1000"],
    ],
)
def test_unbounded_or_unrelated_operations_refused(args):
    with pytest.raises((RuntimeError, ValueError)):
        check_args(args)


def test_external_runtime_cannot_bypass_guard_without_isolated_flags(tmp_path):
    with pytest.raises(RuntimeError, match="require -I -S -B"):
        verify(tmp_path, tmp_path / "lock")


def test_managed_adapter_uses_checked_interpreter_without_invented_flag(tmp_path, monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return SimpleNamespace(stdout="--backfill --limit", stderr="")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    source = TweetxvaultSource(source_runtime=tmp_path)
    assert "--limit" in source._run("sync", "bookmarks", "--help")
    args = calls[0]
    assert args[:4] == [str(tmp_path / "bin/python"), "-I", "-S", "-B"]
    assert args[-3:] == ["sync", "bookmarks", "--help"]
    assert "--skip-embed" not in args


def test_seal_refuses_dependency_inventory_mismatch(tmp_path):
    lock = tmp_path / "lock"
    lock.write_text("tweetxvault==0.2.5 --hash=sha256:" + "a" * 64 + "\n")
    with pytest.raises(RuntimeError, match="lock mismatch"):
        seal(tmp_path, lock)
