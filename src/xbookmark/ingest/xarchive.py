from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from xbookmark.models import (
    SourceAuthor,
    SourceBookmark,
    SourceCursor,
    SourceLink,
    SourceMedia,
)


def _string(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%a %b %d %H:%M:%S %z %Y",):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                pass
    return None


def _author(record: dict[str, Any]) -> SourceAuthor:
    value = record.get("user") or record.get("author")
    raw: dict[str, Any] = value if isinstance(value, dict) else {}
    author_id = _string(raw.get("id_str") or raw.get("id") or raw.get("rest_id")) or "unknown"
    username = _string(raw.get("screen_name") or raw.get("username")) or "unknown"
    display = _string(raw.get("name") or raw.get("display_name")) or username
    return SourceAuthor(
        author_id=author_id,
        username=username.lstrip("@"),
        display_name=display,
        bio=_string(raw.get("description") or raw.get("bio")),
        profile_url=_string(raw.get("url") or raw.get("profile_url")),
        avatar_url=_string(raw.get("profile_image_url_https") or raw.get("avatar_url")),
    )


def _links(record: dict[str, Any]) -> tuple[SourceLink, ...]:
    candidates: list[dict[str, Any]] = []
    entities_value = record.get("entities")
    entities: dict[str, Any] = entities_value if isinstance(entities_value, dict) else {}
    entity_urls = entities.get("urls")
    if isinstance(entity_urls, list):
        candidates.extend(item for item in entity_urls if isinstance(item, dict))
    urls = record.get("urls")
    if isinstance(urls, list):
        candidates.extend(item for item in urls if isinstance(item, dict))

    output: list[SourceLink] = []
    seen: set[str] = set()
    for item in candidates:
        url = _string(item.get("expanded_url") or item.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        output.append(SourceLink(url=url, display_url=_string(item.get("display_url"))))
    return tuple(output)


def _media_asset(item: dict[str, Any]) -> tuple[str | None, str | None, float | None]:
    media_type = _string(item.get("type")) or "unknown"
    video_value = item.get("video_info")
    video_info: dict[str, Any] = video_value if isinstance(video_value, dict) else {}
    variants_value = video_info.get("variants")
    variants: list[Any] = variants_value if isinstance(variants_value, list) else []
    if media_type in {"video", "animated_gif"}:
        mp4 = [
            variant
            for variant in variants
            if isinstance(variant, dict)
            and variant.get("url")
            and str(variant.get("content_type", "")).lower() == "video/mp4"
        ]
        if mp4:
            best = max(mp4, key=lambda variant: int(variant.get("bitrate") or 0))
            duration_ms = video_info.get("duration_millis")
            duration = float(duration_ms) / 1000.0 if duration_ms is not None else None
            return str(best["url"]), "video/mp4", duration
    url = _string(
        item.get("media_url_https")
        or item.get("media_url")
        or item.get("url")
        or item.get("source_url")
    )
    duration = float(item["duration_seconds"]) if item.get("duration_seconds") is not None else None
    return url, _string(item.get("mime_type")), duration


def _media(record: dict[str, Any]) -> tuple[SourceMedia, ...]:
    raw_items: list[dict[str, Any]] = []
    for key in ("media",):
        value = record.get(key)
        if isinstance(value, list):
            raw_items.extend(item for item in value if isinstance(item, dict))
    extended = record.get("extended_entities")
    if isinstance(extended, dict):
        extended_media = extended.get("media")
        if isinstance(extended_media, list):
            raw_items.extend(item for item in extended_media if isinstance(item, dict))

    output: list[SourceMedia] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_items):
        url, mime_type, duration_seconds = _media_asset(item)
        if not url:
            continue
        media_id = _string(item.get("id_str") or item.get("id") or item.get("media_key"))
        if not media_id:
            media_id = f"url:{url}"
        if media_id in seen:
            continue
        seen.add(media_id)
        original_info = item.get("original_info")
        sizes: dict[str, Any] = original_info if isinstance(original_info, dict) else item
        output.append(
            SourceMedia(
                media_id=media_id or f"media-{index}",
                media_type=_string(item.get("type")) or "unknown",
                source_url=url,
                mime_type=mime_type,
                width=int(sizes["width"]) if sizes.get("width") is not None else None,
                height=int(sizes["height"]) if sizes.get("height") is not None else None,
                duration_seconds=duration_seconds,
                local_source_path=None,
            )
        )
    return tuple(output)


def normalize_xarchive_record(record: dict[str, Any]) -> SourceBookmark:
    tweet_id = _string(record.get("id_str") or record.get("id") or record.get("rest_id"))
    if not tweet_id:
        raise ValueError("xarchive record is missing a tweet id")
    author = _author(record)
    canonical_url = _string(record.get("canonical_url") or record.get("tweet_url"))
    if not canonical_url:
        canonical_url = f"https://x.com/{author.username}/status/{tweet_id}"
    folders: list[str] = []
    for value in (record.get("bookmarkFolder"), record.get("folder")):
        if isinstance(value, str) and value.strip():
            folders.append(value.strip())
    raw_folders = record.get("folders")
    if isinstance(raw_folders, list):
        for value in raw_folders:
            if isinstance(value, str) and value.strip():
                folders.append(value.strip())
    collections = tuple(dict.fromkeys(folders))
    return SourceBookmark(
        tweet_id=tweet_id,
        canonical_url=canonical_url,
        text=_string(record.get("note_tweet_text") or record.get("full_text") or record.get("text"))
        or "",
        created_at=_parse_datetime(record.get("created_at")),
        bookmarked_at=_parse_datetime(record.get("bookmarked_at") or record.get("saved_at")),
        language=_string(record.get("lang") or record.get("language")),
        conversation_id=_string(record.get("conversation_id_str") or record.get("conversation_id")),
        in_reply_to_tweet_id=_string(
            record.get("in_reply_to_status_id_str") or record.get("in_reply_to_tweet_id")
        ),
        quoted_tweet_id=_string(
            record.get("quoted_status_id_str") or record.get("quoted_tweet_id")
        ),
        author=author,
        collections=collections,
        media=_media(record),
        links=_links(record),
        raw_payload=record,
        source_adapter="xarchive",
        source_revision=_string(record.get("source_revision")),
    )


class XArchiveSource:
    def __init__(self, path: Path) -> None:
        self.path = path

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        del cursor
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            for key in ("bookmarks", "tweets", "items", "data"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if not isinstance(payload, list):
            raise ValueError("xarchive export must contain a list of bookmarks")
        for item in payload:
            if isinstance(item, dict):
                yield normalize_xarchive_record(item)

    def checkpoint(self) -> SourceCursor | None:
        return None
