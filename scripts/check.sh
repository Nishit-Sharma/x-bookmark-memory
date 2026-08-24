#!/usr/bin/env bash
set -euo pipefail
python3 -m pytest -q
ruff check src tests
ruff format --check src tests
mypy src/xbookmark
