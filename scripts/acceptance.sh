#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=${PYTHON:-"$ROOT/.venv/bin/python"}
TMP=$(mktemp -d "${TMPDIR:-/tmp}/xbookmark-acceptance.XXXXXX")
trap 'rm -rf "$TMP"' EXIT

DATA="$TMP/data"
RESTORED="$TMP/restored"
BACKUP="$TMP/archive.tar.gz"
JSONL="$TMP/bookmarks.jsonl"
MARKDOWN="$TMP/markdown"
export XBOOKMARK_CONFIG_PATH="$TMP/no-user-config.toml"
export XBOOKMARK_ALLOW_EXTERNAL_VISION=false
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
if [ "${XBOOKMARK_SKIP_MODEL_ACCEPTANCE:-0}" = "1" ]; then
  export XBOOKMARK_TEXT_SEARCH_ONLY=1
fi
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

xbookmark_cmd() {
  "$PYTHON" -m xbookmark.cli "$@"
}

assert_xbookmark_output() {
  pattern=$1
  shift
  output="$TMP/command-output"
  xbookmark_cmd "$@" >"$output"
  grep -q -- "$pattern" "$output"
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
assert_xbookmark_output 'inserted=3' \
  import xarchive "$ROOT/tests/fixtures/xarchive.json" --data-dir "$DATA"

XBOOKMARK_TWEETXVAULT_EXPORT_PATH="$ROOT/tests/fixtures/tweetxvault-current.json" \
  assert_xbookmark_output '"tweet_id": "900"' recall 'checkpoint compaction' --data-dir "$DATA"

assert_xbookmark_output '"tweet_id": "1001"' search 'memory from:alice' --data-dir "$DATA"
assert_xbookmark_output '"matched_document_kind": "x_article"' \
  search 'checkpoint compaction' --data-dir "$DATA"
assert_xbookmark_output 'Checkpoint compaction preserves episodic recall' show 900 --no-thread --data-dir "$DATA"

# Queue the documented enrichment work without making acceptance depend on the public internet.
assert_xbookmark_output '^queued=' enrich --tweet-id 900 --budget 0 --data-dir "$DATA"

xbookmark_cmd export jsonl "$JSONL" --data-dir "$DATA" >/dev/null
test "$(wc -l < "$JSONL")" -eq 4
xbookmark_cmd export markdown "$MARKDOWN" --data-dir "$DATA" >/dev/null
test -f "$MARKDOWN/1001.md"
test -f "$MARKDOWN/900.md"

xbookmark_cmd backup "$BACKUP" --data-dir "$DATA" >/dev/null
xbookmark_cmd restore "$BACKUP" --data-dir "$RESTORED" >/dev/null
assert_xbookmark_output '"tweet_id": "900"' \
  search 'checkpoint compaction' --data-dir "$RESTORED"
xbookmark_cmd doctor --data-dir "$RESTORED" >/dev/null

if [ "${XBOOKMARK_SKIP_MODEL_ACCEPTANCE:-0}" = "1" ]; then
  printf 'SKIP: semantic model acceptance explicitly deferred\n'
elif "$PYTHON" - <<'PY' >/dev/null 2>&1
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

printf 'acceptance: core PASS; semantic gate separate\n'
