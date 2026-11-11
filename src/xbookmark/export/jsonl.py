from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from xbookmark.db import ArchiveDB

_SECRET_QUERY_KEYS = {
    "api_key",
    "x_api_key",
    "apikey",
    "credential",
    "x-goog-credential",
    "x-goog-signature",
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
    return any(_secret_field(key) for key in keys)


def _secret_field(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return normalized in {item.replace("-", "_") for item in _SECRET_QUERY_KEYS} or any(
        part in normalized
        for part in ("token", "password", "secret", "cookie", "signature", "credential")
    )


def _sanitize_url(value: str, depth: int = 0) -> str:
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return value
        pairs = parse_qsl(parsed.query, keep_blank_values=True)

        def nested(item: str) -> str:
            if depth >= 4:
                # Do not relay arbitrarily deep URL encoding as apparently safe text.
                return "[redacted nested value]"
            decoded = item
            from urllib.parse import unquote

            for _ in range(4):
                if "http://" in decoded.lower() or "https://" in decoded.lower():
                    return _sanitize_text(decoded, depth + 1)
                changed = unquote(decoded)
                if changed == decoded:
                    break
                decoded = changed
            if unquote(decoded) != decoded or re.search(
                r"(?:token|api.?key|credential|signature)(?:=|%3d)", decoded, re.I
            ):
                return "[redacted nested value]"
            return item

        clean = [(key, nested(item)) for key, item in pairs if not _secret_field(key)]
        # Fragments can contain OAuth tokens or signed query parameters too.
        fragment = parsed.fragment
        fragment_pairs = parse_qsl(fragment.lstrip("?"), keep_blank_values=True)
        clean_fragments = [(k, nested(v)) for k, v in fragment_pairs if not _secret_field(k)]
        if clean_fragments != fragment_pairs:
            fragment = urlencode(clean_fragments)
        netloc = parsed.netloc
        if parsed.username or parsed.password:
            host = parsed.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            netloc = host + (f":{parsed.port}" if parsed.port else "")
        if clean == pairs and netloc == parsed.netloc and fragment == parsed.fragment:
            return value
        return urlunsplit((parsed.scheme, netloc, parsed.path, urlencode(clean), fragment))
    except ValueError:
        # A recognizable credential URL must not escape because its port is malformed.
        return "[redacted URL]"


def _sanitize_text(value: str, depth: int = 0) -> str:
    # Handle every URL in prose, not just fields that contain exactly one URL.
    return re.sub(
        r"https?://[^\s<>\"']+",
        lambda match: _sanitize_url(match[0], depth),
        value,
        flags=re.IGNORECASE,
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
        return _sanitize_text(value)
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
