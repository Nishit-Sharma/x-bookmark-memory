#!/bin/sh
set -eu
# The legacy mixed-runtime installer is retired. Use the guarded isolated layout.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec "$ROOT/scripts/install-agent.sh" "$@"
