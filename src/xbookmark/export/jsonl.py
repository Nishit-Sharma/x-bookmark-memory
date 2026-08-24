from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from xbookmark.db import ArchiveDB


_SECRET_QUERY_KEYS = {
    "signature",
    "sig",
    "token",
    "auth",
    "authorization",
    "x-amz-signature",
    "x-amz-credential",
}


def _signed_url(url: str) -> bool:
    try:
        keys = {key.lower() for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)}
    except ValueError:
        return False
    return bool(keys & _SECRET_QUERY_KEYS)


def portable_bookmark(detail: dict[str, Any]) -> dict[str, Any]:
    output = dict(detail)
    clean_media: list[dict[str, Any]] = []
    for media in detail.get("media", []):
        item = dict(media)
        if item.get("local_relative_path") and item.get("source_url") and _signed_url(str(item["source_url"])):
            item["source_url"] = None
        clean_media.append(item)
    output["media"] = clean_media
    return output


def export_jsonl(db: ArchiveDB, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for tweet_id in db.list_bookmark_ids():
            detail = db.get_bookmark(tweet_id)
            if detail is None:
                continue
            handle.write(json.dumps(portable_bookmark(detail), ensure_ascii=False, default=str))
            handle.write("\n")
    return path
