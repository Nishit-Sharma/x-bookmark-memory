from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any

from xbookmark.db import ArchiveDB
from xbookmark.export.jsonl import portable_bookmark


def _render(detail: dict[str, Any]) -> str:
    detail = portable_bookmark(detail)
    author = detail.get("author") or {}
    lines = [
        f"# @{author.get('username', 'unknown')} on X",
        "",
        str(detail.get("text") or ""),
        "",
        f"Original: {detail.get('canonical_url')}",
        f"Tweet ID: {detail.get('tweet_id')}",
        f"Author: {author.get('display_name', '')} (@{author.get('username', '')})",
        f"Saved: {detail.get('first_bookmarked_at') or ''}",
        f"Source: {detail.get('source_adapter') or ''}",
    ]
    collections = detail.get("collections") or []
    if collections:
        lines.append(f"Collections: {', '.join(str(item) for item in collections)}")
    links = detail.get("links") or []
    if links:
        lines.extend(["", "## Links", ""])
        for link in links:
            lines.append(f"- {link.get('resolved_url') or link.get('original_url')}")
    media = detail.get("media") or []
    if media:
        lines.extend(["", "## Media", ""])
        for item in media:
            location = item.get("local_relative_path") or item.get("source_url")
            lines.append(f"- {item.get('media_type', 'media')}: {location}")
    lines.append("")
    return "\n".join(lines)


def export_markdown(db: ArchiveDB, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for tweet_id in db.list_bookmark_ids():
        detail = db.get_bookmark(tweet_id)
        if detail is None:
            continue
        filename = tweet_id if tweet_id.isdecimal() else sha256(tweet_id.encode()).hexdigest()
        (directory / f"{filename}.md").write_text(_render(detail), encoding="utf-8")
    return directory
