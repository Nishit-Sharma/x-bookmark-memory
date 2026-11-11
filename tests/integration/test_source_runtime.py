"""Optional complete base-runtime acceptance. Always synthetic auth/HTTP/storage."""

import json
import os
import subprocess
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parents[2] / "src/xbookmark"
RUNTIME = os.getenv("XBOOKMARK_TEST_SOURCE_RUNTIME")
pytestmark = pytest.mark.skipif(
    not RUNTIME, reason="requires explicitly staged base-only source runtime"
)


def command(*args):
    return [
        str(Path(RUNTIME) / "bin/python"),
        "-I",
        "-S",
        "-B",
        str(PACKAGE / "source_runtime.py"),
        str(RUNTIME),
        str(PACKAGE / "source-base-lock.txt"),
        *args,
    ]


def test_complete_installed_public_cli_with_fake_providers(tmp_path):
    hostile = tmp_path / "hostile"
    hostile.mkdir()
    (hostile / "onnxruntime.py").write_text(
        "raise AssertionError('foreign model module imported')\n"
    )
    env = {**os.environ, "PYTHONPATH": str(hostile)}
    fixture = Path(__file__).parents[1] / "fixtures/source_runtime/public_cli_probe.py"
    result = subprocess.run(
        [*command()[:4], str(fixture), str(RUNTIME), str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "PUBLIC-CLI-RESULTS.json").read_text())
    assert report["public_cli"] == "PASS" and report["model_modules_imported"] == []
    assert report["historical_pending_scans"] == report["vectors_written"] == 0


@pytest.mark.parametrize("case", ["pth", "model", "source", "version"])
def test_contamination_and_drift_refused_before_cli(tmp_path, case):
    runtime = Path(RUNTIME)
    site = runtime / "lib/python3.12/site-packages"
    marker = tmp_path / "STARTUP-RAN"
    paths = {
        "pth": site / "hostile-test.pth",
        "model": site / "onnxruntime.py",
        "source": site / "tweetxvault/sync.py",
        "version": next(site.glob("tweetxvault-*.dist-info/METADATA")),
    }
    path = paths[case]
    prior = path.read_bytes() if path.exists() else None
    try:
        if case == "pth":
            path.write_text(f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n")
        elif case == "model":
            path.write_text("raise AssertionError('model module imported')\n")
        elif case == "source":
            path.write_bytes(prior + b"\n# synthetic drift\n")
        else:
            path.write_bytes(prior.replace(b"Version: 0.2.5", b"Version: 0.2.6"))
        result = subprocess.run(
            command("sync", "bookmarks", "--help"), capture_output=True, text=True, timeout=20
        )
        assert result.returncode == 2 and not result.stdout
        assert "verification or operation failed" in result.stderr
        assert not marker.exists()
    finally:
        if prior is None:
            path.unlink()
        else:
            path.write_bytes(prior)


def test_real_public_help_only_and_no_site_hooks():
    result = subprocess.run(
        command("sync", "bookmarks", "--help"), capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
    assert "Sync bookmarked tweets" in result.stdout + result.stderr


def test_managed_recall_through_checked_children_fake_public_providers(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import xbookmark.cli as cli
    from xbookmark.ingest.tweetxvault import TweetxvaultSource

    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    monkeypatch.delenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", raising=False)
    fixture = Path(__file__).parents[1] / "fixtures/source_runtime/public_cli_probe.py"
    original_run = subprocess.run
    calls = []

    def guarded_fake_run(args, **kwargs):
        assert args[1:4] == ["-I", "-S", "-B"]
        assert args[4] == str(PACKAGE / "source_runtime.py")
        operation = args[7:]
        assert "--skip-embed" not in operation
        calls.append(operation)
        # Only the test harness replaces providers after real bootstrap verification.
        # Production bootstrap has no hook for importing a fixture or bypassing it.
        return original_run(
            [*args[:4], str(fixture), str(RUNTIME), str(tmp_path), *operation], **kwargs
        )

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", guarded_fake_run)
    monkeypatch.setattr(
        cli, "_sync_source", lambda *a: TweetxvaultSource(source_runtime=Path(RUNTIME))
    )
    result = CliRunner().invoke(
        cli.app, ["recall", "isolatedneedle", "--data-dir", str(tmp_path / "archive")]
    )
    assert result.exit_code == 0, result.output
    assert '"tweet_id": "123"' in result.stdout
    receipt = json.loads(
        next(
            line.removeprefix("receipt: ")
            for line in result.stderr.splitlines()
            if line.startswith("receipt: ")
        )
    )
    assert receipt["upstream_embedding"] == "unavailable_in_isolated_runtime"
    assert receipt["previous_boundary_reached"] == "unknown"
    assert len(calls) == 3 and calls[0] == ["sync", "bookmarks", "--help"]


def test_checked_thread_dispatch_in_actual_sidecar_with_fake_provider(tmp_path):
    """Real isolated interpreter/verification/reader load; live reader/provider is synthetic."""
    probe = tmp_path / "thread_probe.py"
    probe.write_text("""import json, runpy, sys
from pathlib import Path
runtime, package = Path(sys.argv[1]), Path(sys.argv[2])
bootstrap = runpy.run_path(str(package / "source_runtime.py"))
bootstrap["verify"](runtime, package / "source-base-lock.txt")
original = runpy.run_path

def reader(path, *args, **kwargs):
    module = original(path, *args, **kwargs)
    if Path(path).name == "author_threads.py":
        async def live(root, author, settings):
            async def fetch(focal, cursor):
                return {"data": {"entries": [{"entryId": "tweet-100", "content": {
                    "itemContent": {"tweet_results": {"result": {
                        "rest_id": root, "legacy": {"full_text": "synthetic thread",
                            "reply_count": 0}, "core": {"user_results": {"result": {
                                "rest_id": author, "core": {"screen_name": "synthetic"}}}}}}}}}]}}
            return await module["traverse"](
                root, author, fetch, timeout_seconds=settings.tweetxvault_timeout_seconds)
        module["_live_thread"] = live
    return module
runpy.run_path = reader
bootstrap["dispatch"](runtime, ["thread", "read", "100", "author", "--timeout", "5"])
assert not any(name in sys.modules for name in bootstrap["FORBIDDEN"])
assert "xbookmark.db" not in sys.modules
""")
    result = subprocess.run(
        [
            str(Path(RUNTIME) / "bin/python"),
            "-I",
            "-S",
            "-B",
            str(probe),
            str(RUNTIME),
            str(PACKAGE),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["posts"][0]["text"] == "synthetic thread"
    assert payload["pages_fetched"] == 1
    assert payload["exhaustive"] is False
