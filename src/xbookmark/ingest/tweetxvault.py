from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir

from xbookmark.models import SourceAuthor, SourceBookmark, SourceCursor, SourceLink, SourceMedia


def _string(value: Any) -> str | None:
    return None if value is None else str(value)


def _datetime(value: Any) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            return datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y")
        except ValueError:
            return None


def _load_records(path: Path) -> tuple[list[dict[str, Any]], str]:
    payload_bytes = path.read_bytes()
    digest = hashlib.sha256(payload_bytes).hexdigest()
    text = payload_bytes.decode("utf-8")
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        payload = json.loads(text)
        if isinstance(payload, dict):
            for key in ("bookmarks", "tweets", "items", "data"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        rows = payload
    if not isinstance(rows, list):
        raise ValueError("tweetxvault export must contain a JSON array or JSONL records")
    return [row for row in rows if isinstance(row, dict)], digest


def normalize_tweetxvault_record(
    record: dict[str, Any], *, media_base_dir: Path | None = None
) -> SourceBookmark:
    tweet_id = _string(record.get("tweet_id") or record.get("id") or record.get("id_str"))
    if not tweet_id:
        raise ValueError("tweetxvault record is missing tweet_id")
    author_raw = record.get("author") if isinstance(record.get("author"), dict) else {}
    username = _string(record.get("author_username") or author_raw.get("username")) or "unknown"
    author = SourceAuthor(
        author_id=_string(record.get("author_id") or author_raw.get("id")) or "unknown",
        username=username.lstrip("@"),
        display_name=_string(record.get("author_display_name") or author_raw.get("display_name") or author_raw.get("name")) or username,
        bio=_string(author_raw.get("bio") or author_raw.get("description")),
        profile_url=_string(author_raw.get("profile_url") or author_raw.get("url")),
        avatar_url=_string(author_raw.get("avatar_url") or author_raw.get("profile_image_url")),
    )

    media_rows: list[SourceMedia] = []
    raw_media: list[dict[str, Any]] = []
    if isinstance(record.get("media"), list):
        raw_media.extend(item for item in record["media"] if isinstance(item, dict))
    article = record.get("article") if isinstance(record.get("article"), dict) else {}
    if isinstance(article.get("media"), list):
        raw_media.extend(item for item in article["media"] if isinstance(item, dict))
    if raw_media:
        for index, item in enumerate(raw_media):
            if not isinstance(item, dict):
                continue
            source_url = _string(
                item.get("media_url")
                or item.get("source_url")
                or item.get("url")
                or item.get("thumbnail_url")
            )
            if not source_url:
                continue
            download = item.get("download") if isinstance(item.get("download"), dict) else {}
            local_path = _string(item.get("local_path") or download.get("local_path"))
            if local_path:
                candidate = Path(local_path).expanduser()
                if not candidate.is_absolute() and media_base_dir is not None:
                    candidate = media_base_dir / candidate
                if not candidate.is_absolute() or not candidate.is_file():
                    local_path = None
                else:
                    local_path = str(candidate)
            duration_ms = item.get("duration_millis")
            duration_seconds = (
                float(duration_ms) / 1000.0
                if duration_ms is not None
                else float(item["duration_seconds"])
                if item.get("duration_seconds") is not None
                else None
            )
            media_rows.append(
                SourceMedia(
                    media_id=_string(item.get("media_key") or item.get("media_id"))
                    or f"{tweet_id}:{index}",
                    media_type=_string(item.get("media_type") or item.get("type")) or "unknown",
                    source_url=source_url,
                    mime_type=_string(item.get("content_type") or item.get("mime_type") or download.get("content_type")),
                    width=int(item["width"]) if item.get("width") is not None else None,
                    height=int(item["height"]) if item.get("height") is not None else None,
                    duration_seconds=duration_seconds,
                    local_source_path=local_path,
                )
            )

    links: list[SourceLink] = []
    raw_urls = record.get("urls")
    if isinstance(raw_urls, list):
        seen: set[str] = set()
        for item in raw_urls:
            if not isinstance(item, dict):
                continue
            resolved = item.get("resolved") if isinstance(item.get("resolved"), dict) else {}
            url = _string(
                resolved.get("canonical_url")
                or item.get("canonical_url")
                or item.get("expanded_url")
                or item.get("url")
            )
            if not url or url in seen:
                continue
            seen.add(url)
            links.append(SourceLink(url=url, display_url=_string(item.get("display_url"))))

    canonical_url = _string(record.get("canonical_url"))
    if not canonical_url:
        canonical_url = f"https://x.com/{author.username}/status/{tweet_id}"
    collection_raw = record.get("collection") if isinstance(record.get("collection"), dict) else {}
    collection = _string(record.get("collection_type") or collection_raw.get("type"))
    collections = (collection,) if collection else ("bookmarks",)
    return SourceBookmark(
        tweet_id=tweet_id,
        canonical_url=canonical_url,
        text=_string(record.get("text") or record.get("note_tweet_text")) or "",
        created_at=_datetime(record.get("created_at")),
        bookmarked_at=_datetime(record.get("added_at") or record.get("bookmarked_at") or collection_raw.get("added_at")),
        language=_string(record.get("lang")),
        conversation_id=_string(record.get("conversation_id")),
        in_reply_to_tweet_id=_string(record.get("in_reply_to_tweet_id")),
        quoted_tweet_id=_string(record.get("quoted_tweet_id")),
        author=author,
        collections=collections,
        media=tuple(media_rows),
        links=tuple(links),
        raw_payload=record,
        source_adapter="tweetxvault",
        source_revision=_string(record.get("last_seen_at") or record.get("synced_at")),
    )


class TweetxvaultSource:
    name = "tweetxvault"

    def __init__(
        self,
        *,
        export_path: Path | None = None,
        executable: str | None = None,
        media_base_dir: Path | None = None,
    ) -> None:
        if export_path is None and not executable:
            raise ValueError("tweetxvault source requires export_path or executable")
        self.export_path = export_path
        self.executable = executable
        self.media_base_dir = media_base_dir or Path(user_data_dir("tweetxvault"))
        self._checkpoint: SourceCursor | None = None

    def _export(self) -> tuple[Path, bool]:
        if self.export_path is not None:
            return self.export_path.expanduser(), False
        subprocess.run(
            [str(self.executable), "sync", "bookmarks"],
            check=True,
            capture_output=True,
            text=True,
        )
        fd, temp_name = tempfile.mkstemp(prefix="xbookmark-tweetxvault-", suffix=".json")
        Path(temp_name).unlink(missing_ok=True)
        import os

        os.close(fd)
        out = Path(temp_name)
        subprocess.run(
            [
                str(self.executable),
                "export",
                "json",
                "--collection",
                "bookmarks",
                "--out",
                str(out),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return out, True

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        path, temporary = self._export()
        try:
            rows, digest = _load_records(path)
            if cursor is not None and cursor.value == digest:
                self._checkpoint = cursor
                return
            for row in rows:
                yield normalize_tweetxvault_record(row, media_base_dir=self.media_base_dir)
            self._checkpoint = SourceCursor(value=digest)
        finally:
            if temporary:
                path.unlink(missing_ok=True)

    def checkpoint(self) -> SourceCursor | None:
        return self._checkpoint
