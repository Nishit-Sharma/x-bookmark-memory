"""Public evidence metadata. Extraction and agent inspection are different facts."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse


def domain_matches(url: str, domain: str) -> bool:
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    domain = domain.lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def redacted(value: Any) -> Any:
    from xbookmark.export.jsonl import _sanitize

    return _sanitize(value)


def safe_error(exc: Exception) -> str:
    # Exception text from network clients can contain signed URLs, headers or payloads.
    if type(exc).__name__ == "OptionalFeatureUnavailable":
        return str(exc)
    message = str(exc)
    # Only producer-owned, exact grammars are safe. Never relay subprocess output,
    # arbitrary exception prose, URLs, paths or headers.
    safe_patterns = (
        r"official API HTTP [1-5][0-9]{2}; no checkpoint committed",
        r"official API (?:foreground time budget exceeded|"
        r"transport failure; no checkpoint committed|"
        r"retry-after exceeds foreground wait budget; retry later)",
        r"tweetxvault lacks (?:required bounded-sync capabilities; no sync attempted|"
        r"selected article refresh capability)",
        r"tweetxvault cannot disable automatic embedding; no sync attempted",
        r"isolated source runtime operation failed; upstream outcome unknown",
        r"tweetxvault (?:sync bookmarks|articles refresh|export json) timed out",
        r"tweetxvault (?:sync bookmarks|articles refresh|export json) failed \(exit [0-9]+\); "
        r"authentication not established; no automatic account recovery",
    )
    if any(re.fullmatch(pattern, message) for pattern in safe_patterns):
        return message
    return type(exc).__name__


def archive_status(path: Path) -> dict[str, Any]:
    """Do not create a database, WAL, schema, or run a processor."""
    if not path.exists():
        return {
            "archive": "missing",
            "remote_coverage": "unknown",
            "agent_read_status": "not_opened",
        }
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        return {
            "archive": "snapshot_required",
            "remote_coverage": "unknown",
            "reason": "active WAL; quiescent snapshot required for immutable metadata read",
        }
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        tables = {
            r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        result: dict[str, Any] = {
            "archive": "available",
            "remote_coverage": "unknown",
            "agent_read_status": "not_opened",
        }
        if "sync_receipts" in tables:
            row = connection.execute(
                "SELECT receipt_json FROM sync_receipts ORDER BY observed_at DESC LIMIT 1"
            ).fetchone()
            result["last_receipt"] = json.loads(row[0]) if row else None
        if "schema_meta" in tables:
            row = connection.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()
            result["schema_version"] = row[0] if row else "legacy"
        result["optional_processing"] = "not_tested"
        return cast(dict[str, Any], redacted(result))
    finally:
        connection.close()


def provenance_summary(value: dict[str, Any]) -> dict[str, Any]:
    value = cast(dict[str, Any], redacted(value))
    result = {
        key: str(item)[:500] if isinstance(item, str) else item
        for key, item in value.items()
        if key not in {"segments", "text", "raw_payload", "posts", "previously_observed_posts"}
    }
    if isinstance(value.get("segments"), list):
        result["segment_count"] = len(value["segments"])
    return cast(dict[str, Any], redacted(result))
