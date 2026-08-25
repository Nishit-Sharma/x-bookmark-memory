#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

XBOOKMARK_BIN=${XBOOKMARK_BIN:-}
if [ -z "$XBOOKMARK_BIN" ] && [ -x "$ROOT/.venv/bin/xbookmark" ]; then
  XBOOKMARK_BIN="$ROOT/.venv/bin/xbookmark"
fi
if [ -z "$XBOOKMARK_BIN" ]; then
  XBOOKMARK_BIN=$(command -v xbookmark || true)
fi
if [ -z "$XBOOKMARK_BIN" ]; then
  echo "xbookmark is not on PATH and $ROOT/.venv/bin/xbookmark was not found. Set XBOOKMARK_BIN=/absolute/path/to/xbookmark." >&2
  exit 2
fi

TWEETXVAULT_BIN=${XBOOKMARK_TWEETXVAULT_EXECUTABLE:-}
if [ -z "$TWEETXVAULT_BIN" ] && [ -x "$ROOT/.venv/bin/tweetxvault" ]; then
  TWEETXVAULT_BIN="$ROOT/.venv/bin/tweetxvault"
fi
if [ -z "$TWEETXVAULT_BIN" ]; then
  TWEETXVAULT_BIN=$(command -v tweetxvault || true)
fi

OS=$(uname -s)
case "$OS" in
  Linux)
    DIR="$HOME/.config/systemd/user"
    mkdir -p "$DIR"
    cat > "$DIR/xbookmark-sync.service" <<SERVICE
[Unit]
Description=Sync X bookmark memory

[Service]
Type=oneshot
Environment="XBOOKMARK_TWEETXVAULT_EXECUTABLE=$TWEETXVAULT_BIN"
ExecStart=$XBOOKMARK_BIN sync --enrich-budget 100
SERVICE
    cat > "$DIR/xbookmark-sync.timer" <<'TIMER'
[Unit]
Description=Sync X bookmark memory every three hours

[Timer]
OnBootSec=5m
OnUnitActiveSec=3h
Persistent=true

[Install]
WantedBy=timers.target
TIMER
    systemctl --user daemon-reload
    systemctl --user enable --now xbookmark-sync.timer
    echo "Installed user timer: xbookmark-sync.timer"
    ;;
  Darwin)
    DIR="$HOME/Library/LaunchAgents"
    mkdir -p "$DIR"
    cat > "$DIR/com.xbookmark.sync.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.xbookmark.sync</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>XBOOKMARK_TWEETXVAULT_EXECUTABLE</key><string>$TWEETXVAULT_BIN</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string>$XBOOKMARK_BIN</string>
    <string>sync</string>
    <string>--enrich-budget</string>
    <string>100</string>
  </array>
  <key>StartInterval</key><integer>10800</integer>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
    launchctl bootout "gui/$(id -u)" "$DIR/com.xbookmark.sync.plist" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$DIR/com.xbookmark.sync.plist"
    echo "Installed LaunchAgent: com.xbookmark.sync"
    ;;
  *)
    echo "Unsupported OS: $OS. Use the cron example in docs/operations.md." >&2
    exit 2
    ;;
esac
