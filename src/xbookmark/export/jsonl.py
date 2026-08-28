from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from xbookmark.db import ArchiveDB

_SECRET_QUERY_KEYS = {
    "signature",
    "sig",
    "token",
    "auth",
    "authorization",
    "x-amz-signature",
    "x-amz-credential",
    "password",
    "secret",
    "cookie",
    "ct0",
}


def _signed_url(url: str) -> bool:
    try:
        keys = {key.lower() for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)}
    except ValueError:
        return False
    return bool(keys & _SECRET_QUERY_KEYS)


def _secret_field(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return normalized in {item.replace("-", "_") for item in _SECRET_QUERY_KEYS} or any(
        part in normalized for part in ("token", "password", "secret", "cookie")
    )


def _sanitize_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
    except ValueError:
        return value
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return value
    clean = [(key, item) for key, item in pairs if not _secret_field(key)]
    if len(clean) == len(pairs):
        return value
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(clean), parsed.fragment)
    )


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "[redacted]" if _secret_field(str(key)) else _sanitize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return _sanitize_url(value)
    return value


def portable_bookmark(detail: dict[str, Any]) -> dict[str, Any]:
    output = dict(detail)
    clean_media: list[dict[str, Any]] = []
    for media in detail.get("media", []):
        item = dict(media)
        if (
            item.get("local_relative_path")
            and item.get("source_url")
            and _signed_url(str(item["source_url"]))
        ):
            item["source_url"] = None
        clean_media.append(item)
    output["media"] = clean_media
    return cast(dict[str, Any], _sanitize(output))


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
