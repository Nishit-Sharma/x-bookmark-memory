#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VENV=${XBOOKMARK_VENV:-"$ROOT/.venv"}
PYTHON=${PYTHON:-python3}

"$PYTHON" -m venv "$VENV"
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install "$ROOT[all]" tweetxvault

echo "Installed xbookmark and tweetxvault in $VENV"
echo "Run: $VENV/bin/xbookmark doctor"
