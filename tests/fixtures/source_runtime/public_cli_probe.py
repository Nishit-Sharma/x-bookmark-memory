"""Installed upstream public CLI, fake HTTP/storage/auth only; run -I -S -B."""

import json
import runpy
import socket
import sys
from pathlib import Path
from types import SimpleNamespace as NS

root = Path(sys.argv[2])
runtime = Path(sys.argv[1])
package = Path(__file__).parents[3] / "src/xbookmark"
bootstrap = runpy.run_path(str(package / "source_runtime.py"))
manifest = bootstrap["verify"](runtime, package / "source-base-lock.txt")
import httpx  # noqa: E402 -- verified isolated path must precede third-party imports
import tweetxvault.cli as cli  # noqa: E402
import tweetxvault.sync as sync  # noqa: E402
from tweetxvault.config import AppConfig  # noqa: E402

calls = []


def no_connect(*a, **kw):
    raise AssertionError("real network forbidden")


socket.socket.connect = no_connect
cfg = AppConfig()
paths = NS(
    lock_file=root / "fake-never-opened.lock", query_id_cache=root / "fake-never-opened.json"
)
cli.load_config = lambda: (cfg, paths)
sync.load_config = lambda: (cfg, paths)
sync.ensure_paths = lambda p: p
cli._prepare_auth_override = lambda c, *a, **kw: (c, NS(user_id="fixture"))


async def preflight(**kw):
    return NS(
        auth=NS(user_id="fixture"),
        query_ids={"Bookmarks": "fixture-query"},
        probes={"bookmarks": NS(ready=True)},
    )


sync.run_preflight = preflight


class Store:
    def ensure_archive_owner_id(self, *a):
        calls.append("owner-checked-fake")

    def get_sync_state(self, *a):
        return NS(backfill_incomplete=False, backfill_cursor=None, last_head_tweet_id=None)

    def persist_page(self, **kw):
        calls.append("page-persisted-fake")

    def count_unembedded(self):
        raise AssertionError("historical pending count forbidden")

    def get_unembedded_tweets(self, **kw):
        raise AssertionError("historical scan forbidden")

    def write_embeddings(self, *a):
        raise AssertionError("vector write forbidden")

    def optimize(self):
        calls.append("optimized-fake")

    def close(self):
        calls.append("closed-fake")


class Lock:
    def __init__(self, *a):
        pass

    def acquire(self):
        pass

    def release(self):
        pass


sync.ProcessLock = Lock
sync.open_archive_store = lambda *a, **kw: Store()
sync.QueryIdStore = lambda *a: NS()


def request(req):
    calls.append("http-mock")
    return httpx.Response(200, json={"data": {}})


sync.build_async_client = lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(request))
args = sys.argv[3:] or [
    "sync",
    "bookmarks",
    "--backfill",
    "--limit",
    "5",
    "--browser",
    "helium",
    "--skip-enrich",
    "--skip-articles",
    "--skip-media",
    "--skip-unfurl",
    "--skip-threads",
]
cli._open_store_for_read = lambda console: (Store(), paths)
cli._with_auto_optimize = lambda store, p, console, fn: fn(store)


def export_fixture(store, *, collection, out_path):
    assert collection == "bookmark"
    out_path.write_text(json.dumps([{"tweet_id": "123", "text": "isolatedneedle"}]))


cli.export_json_archive = export_fixture
try:
    bootstrap["dispatch"](runtime, args, helium=True)
except SystemExit as exc:
    assert exc.code in (None, 0), exc
if args[:2] == ["sync", "bookmarks"] and "--help" not in args:
    assert calls == [
        "owner-checked-fake",
        "http-mock",
        "page-persisted-fake",
        "optimized-fake",
        "closed-fake",
    ], calls
assert not any(n in sys.modules for n in bootstrap["FORBIDDEN"])
result = {
    "public_cli": "PASS",
    "actual_upstream_version": manifest["distributions"]["tweetxvault"],
    "fake_provider_calls": calls,
    "historical_pending_scans": 0,
    "vectors_written": 0,
    "model_modules_imported": [],
    "real_network": False,
    "real_storage": False,
    "scope": "complete installed public CLI/finalizer; fake auth, HTTP and storage",
}
(root / "PUBLIC-CLI-RESULTS.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result))
