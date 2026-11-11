#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=${PYTHON:-python3.12}
RUNTIME=${XBOOKMARK_RUNTIME_DIR:-"$ROOT/.candidate-install/runtime"}
SOURCE_RUNTIME=${XBOOKMARK_SOURCE_RUNTIME_DIR:-"$ROOT/.candidate-install/source-runtime"}
BIN_DIR=${XBOOKMARK_BIN_DIR:-"$ROOT/.candidate-install/bin"}
SKILLS_DIR=${XBOOKMARK_SKILLS_DIR:-"$ROOT/.candidate-install/skills"}

# Resolve every destination against the caller's physical working directory before
# provisioning or linking; symlink targets must not depend on BIN_DIR.
INSTALL_BASE=$(pwd -P)
absolute_install_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$INSTALL_BASE" "$1" ;;
  esac
}
RUNTIME=$(absolute_install_path "$RUNTIME")
SOURCE_RUNTIME=$(absolute_install_path "$SOURCE_RUNTIME")
BIN_DIR=$(absolute_install_path "$BIN_DIR")
SKILLS_DIR=$(absolute_install_path "$SKILLS_DIR")

# Refuse replacement; production activation is a separate reviewed operation.
for target in "$SOURCE_RUNTIME" "$RUNTIME" "$BIN_DIR/xbookmark" "$BIN_DIR/tweetxvault" "$BIN_DIR/tweetxvault-helium" "$SKILLS_DIR/x-bookmarks"; do
  if [ -e "$target" ] || [ -L "$target" ]; then
    echo "Refusing to replace an existing runtime, CLI or skill: $target" >&2
    exit 2
  fi
done
"$PYTHON" -m venv "$RUNTIME"
"$RUNTIME/bin/python" -m pip install --upgrade pip
"$RUNTIME/bin/python" -m pip install "$ROOT[search,enrich,transcribe]"

# A separate base-only source environment keeps model extras out of upstream sync.
# This lock is reviewed for CPython 3.12/macOS arm64; incompatible platforms fail closed.
"$PYTHON" -m venv "$SOURCE_RUNTIME"
"$SOURCE_RUNTIME/bin/python" -I -m pip install --index-url https://pypi.org/simple \
  --only-binary=:all: --require-hashes -r "$ROOT/src/xbookmark/source-base-lock.txt"
"$RUNTIME/bin/python" -m xbookmark.source_runtime seal "$SOURCE_RUNTIME" \
  "$ROOT/src/xbookmark/source-base-lock.txt"

"$PYTHON" -I -S "$ROOT/src/xbookmark/deployment.py" "$RUNTIME" "$SOURCE_RUNTIME"

mkdir -p "$BIN_DIR" "$SKILLS_DIR/x-bookmarks"
ln -sfn "$RUNTIME/bin/xbookmark" "$BIN_DIR/xbookmark"
ln -sfn "$RUNTIME/bin/tweetxvault-guarded" "$BIN_DIR/tweetxvault"
ln -sfn "$RUNTIME/bin/tweetxvault-guarded-helium" "$BIN_DIR/tweetxvault-helium"
cp "$ROOT/skills/x-bookmarks/SKILL.md" "$SKILLS_DIR/x-bookmarks/SKILL.md"

"$RUNTIME/bin/python" -m xbookmark.bundle "$ROOT" "$RUNTIME/bundle.json"
echo "Staged candidate CLI and skill; production activation is not performed."
echo "No MCP server, scheduler, cron job, LaunchAgent, or background process was installed."
echo "Run: $BIN_DIR/xbookmark doctor"
