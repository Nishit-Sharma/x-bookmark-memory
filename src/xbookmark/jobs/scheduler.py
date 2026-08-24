from __future__ import annotations

import shlex
from xml.sax.saxutils import escape


def cron_entry(command: str = "xbookmark sync --enrich-budget 100") -> str:
    return f"0 */3 * * * {command}\n"


def systemd_service(command: str = "xbookmark sync --enrich-budget 100") -> str:
    return f"""[Unit]\nDescription=Sync X bookmark memory\n\n[Service]\nType=oneshot\nExecStart={command}\n"""


def systemd_timer() -> str:
    return """[Unit]\nDescription=Sync X bookmark memory every three hours\n\n[Timer]\nOnBootSec=5m\nOnUnitActiveSec=3h\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n"""


def launchd_plist(command: str = "xbookmark sync --enrich-budget 100") -> str:
    arguments = "\n".join(f"        <string>{escape(part)}</string>" for part in shlex.split(command))
    return f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\">\n<dict>\n    <key>Label</key><string>com.xbookmark.sync</string>\n    <key>ProgramArguments</key>\n    <array>\n{arguments}\n    </array>\n    <key>StartInterval</key><integer>10800</integer>\n    <key>RunAtLoad</key><true/>\n</dict>\n</plist>\n"""
