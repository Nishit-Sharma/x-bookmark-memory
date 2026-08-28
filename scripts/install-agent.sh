#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=${PYTHON:-python3.12}
RUNTIME=${XBOOKMARK_RUNTIME_DIR:-"$HOME/.local/share/x-bookmark-memory-runtime"}
BIN_DIR=${XBOOKMARK_BIN_DIR:-"$HOME/.local/bin"}
SKILLS_DIR=${XBOOKMARK_SKILLS_DIR:-"$HOME/.codex/skills"}

"$PYTHON" -m venv "$RUNTIME"
"$RUNTIME/bin/python" -m pip install --upgrade pip
"$RUNTIME/bin/python" -m pip install "$ROOT[search,enrich]" tweetxvault

mkdir -p "$BIN_DIR" "$SKILLS_DIR/x-bookmarks"
ln -sfn "$RUNTIME/bin/xbookmark" "$BIN_DIR/xbookmark"
ln -sfn "$RUNTIME/bin/tweetxvault" "$BIN_DIR/tweetxvault"
ln -sfn "$RUNTIME/bin/tweetxvault-helium" "$BIN_DIR/tweetxvault-helium"
cp "$ROOT/skills/x-bookmarks/SKILL.md" "$SKILLS_DIR/x-bookmarks/SKILL.md"

echo "Installed the on-demand bookmark CLI and Codex skill."
echo "No MCP server, scheduler, cron job, LaunchAgent, or background process was installed."
echo "Run: $BIN_DIR/xbookmark doctor"
