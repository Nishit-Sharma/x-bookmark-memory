#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/xbookmark-acceptance.XXXXXX")
trap 'rm -rf "$TMP"' EXIT

DATA="$TMP/data"
RESTORED="$TMP/restored"
BACKUP="$TMP/archive.tar.gz"
JSONL="$TMP/bookmarks.jsonl"
MARKDOWN="$TMP/markdown"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

xbookmark_cmd() {
  python3 -m xbookmark.cli "$@"
}

require_optional() {
  if [ "${XBOOKMARK_ALLOW_OPTIONAL_SKIPS:-0}" = "1" ]; then
    printf 'SKIP: %s\n' "$1"
    return 1
  fi
  printf 'ERROR: %s\n' "$1" >&2
  return 2
}

xbookmark_cmd init --data-dir "$DATA" >/dev/null
xbookmark_cmd import xarchive "$ROOT/tests/fixtures/xarchive.json" --data-dir "$DATA" \
  | grep -q 'inserted=3'

XBOOKMARK_TWEETXVAULT_EXPORT_PATH="$ROOT/tests/fixtures/tweetxvault-current.json" \
  xbookmark_cmd sync --source tweetxvault --no-enrich --data-dir "$DATA" \
  | grep -q 'inserted=1'

xbookmark_cmd search 'memory from:alice' --data-dir "$DATA" | grep -q '"tweet_id": "1001"'
xbookmark_cmd search 'checkpoint compaction' --data-dir "$DATA" \
  | grep -q '"matched_document_kind": "x_article"'
xbookmark_cmd show 900 --data-dir "$DATA" | grep -q 'Checkpoint compaction preserves episodic recall'

# Queue the documented enrichment work without making acceptance depend on the public internet.
xbookmark_cmd enrich --budget 0 --data-dir "$DATA" | grep -q '^queued='

xbookmark_cmd export jsonl "$JSONL" --data-dir "$DATA" >/dev/null
test "$(wc -l < "$JSONL")" -eq 4
xbookmark_cmd export markdown "$MARKDOWN" --data-dir "$DATA" >/dev/null
test -f "$MARKDOWN/1001.md"
test -f "$MARKDOWN/900.md"

# Exercise the same read-only service functions registered as MCP tools.
XBOOKMARK_ACCEPTANCE_DATA="$DATA" python3 - <<'PY'
import os
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.mcp.tools import BookmarkTools

db = ArchiveDB.open(Path(os.environ["XBOOKMARK_ACCEPTANCE_DATA"]) / "archive.sqlite3")
try:
    tools = BookmarkTools(db)
    assert tools.search_bookmarks("checkpoint compaction", include_children=True)[0]["tweet_id"] == "900"
    assert tools.search_bookmarks("checkpoint compaction", include_children=False) == []
    assert tools.get_bookmark("1001")["author"]["username"] == "alice"
finally:
    db.close()
PY

xbookmark_cmd backup "$BACKUP" --data-dir "$DATA" >/dev/null
xbookmark_cmd restore "$BACKUP" --data-dir "$RESTORED" >/dev/null
xbookmark_cmd search 'checkpoint compaction' --data-dir "$RESTORED" \
  | grep -q '"tweet_id": "900"'
xbookmark_cmd doctor --data-dir "$RESTORED" >/dev/null

if python3 - <<'PY' >/dev/null 2>&1
import lancedb  # noqa: F401
import fastembed  # noqa: F401
PY
then
  if xbookmark_cmd reindex --data-dir "$DATA" >/dev/null 2>&1; then
    xbookmark_cmd search 'long term context for autonomous software' --data-dir "$DATA" >/dev/null
    xbookmark_cmd related 1001 --limit 3 --data-dir "$DATA" >/dev/null
  else
    require_optional 'semantic dependencies exist but the model/index could not initialize' || status=$?
    if [ "${status:-0}" -eq 2 ]; then exit 2; fi
  fi
else
  require_optional 'semantic acceptance requires the search extra (LanceDB and FastEmbed)' || status=$?
  if [ "${status:-0}" -eq 2 ]; then exit 2; fi
fi

if python3 -c 'import mcp' >/dev/null 2>&1; then
  XBOOKMARK_ACCEPTANCE_DATA="$DATA" python3 - <<'PY'
import os
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.mcp.server import create_mcp_server
from xbookmark.mcp.tools import BookmarkTools

db = ArchiveDB.open(Path(os.environ["XBOOKMARK_ACCEPTANCE_DATA"]) / "archive.sqlite3")
try:
    server = create_mcp_server(BookmarkTools(db))
    assert server is not None
finally:
    db.close()
PY
else
  require_optional 'MCP transport acceptance requires the mcp extra' || status=$?
  if [ "${status:-0}" -eq 2 ]; then exit 2; fi
fi

printf 'acceptance: PASS\n'
