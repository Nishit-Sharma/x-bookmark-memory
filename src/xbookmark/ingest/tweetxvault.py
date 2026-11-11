from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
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


def _media_alt_text(record: dict[str, Any], media: dict[str, Any]) -> str | None:
    for key in ("alt_text", "ext_alt_text"):
        value = media.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    media_key = _string(media.get("media_key") or media.get("media_id"))
    pending = [record.get("raw_json")]
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            if media_key and _string(value.get("media_key") or value.get("id_str")) == media_key:
                for key in ("ext_alt_text", "alt_text"):
                    alt_text = value.get(key)
                    if isinstance(alt_text, str) and alt_text.strip():
                        return alt_text.strip()
            pending.extend(value.values())
    return None


def _load_records(path: Path) -> tuple[list[dict[str, Any]], str]:
    payload_bytes = path.read_bytes()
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
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("tweetxvault export contains a non-object row")
    clean_rows = rows
    stable = json.dumps(clean_rows, sort_keys=True, separators=(",", ":")).encode()
    return clean_rows, hashlib.sha256(stable).hexdigest()


def _relationship_id(value: Any) -> str | None:
    """Retained IDs accept nonblank strings or positive integers, never bools."""
    if isinstance(value, str):
        return value.strip() or None
    if type(value) is int and value > 0:
        return str(value)
    return None


def _focal_legacy(record: dict[str, Any], tweet_id: str) -> dict[str, Any]:
    """Use only the retained focal result, never a recursively found quote/reply."""
    payload = record.get("raw_json")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return {}
    if not isinstance(payload, dict):
        return {}
    legacy = payload.get("legacy")
    if not isinstance(legacy, dict):
        return {}
    for focal, keys in ((payload, ("rest_id", "id_str")), (legacy, ("id_str",))):
        if any(key in focal and _relationship_id(focal[key]) != tweet_id for key in keys):
            return {}
    return legacy


def normalize_tweetxvault_record(
    record: dict[str, Any], *, media_base_dir: Path | None = None
) -> SourceBookmark:
    tweet_id = _string(record.get("tweet_id") or record.get("id") or record.get("id_str"))
    if not tweet_id:
        raise ValueError("tweetxvault record is missing tweet_id")
    legacy = _focal_legacy(record, tweet_id)
    author_value = record.get("author")
    author_raw: dict[str, Any] = author_value if isinstance(author_value, dict) else {}
    username = _string(record.get("author_username") or author_raw.get("username")) or "unknown"
    author = SourceAuthor(
        author_id=_string(record.get("author_id") or author_raw.get("id")) or "unknown",
        username=username.lstrip("@"),
        display_name=_string(
            record.get("author_display_name")
            or author_raw.get("display_name")
            or author_raw.get("name")
        )
        or username,
        bio=_string(author_raw.get("bio") or author_raw.get("description")),
        profile_url=_string(author_raw.get("profile_url") or author_raw.get("url")),
        avatar_url=_string(author_raw.get("avatar_url") or author_raw.get("profile_image_url")),
    )

    media_rows: list[SourceMedia] = []
    raw_media: list[dict[str, Any]] = []
    record_media = record.get("media")
    if isinstance(record_media, list):
        raw_media.extend(item for item in record_media if isinstance(item, dict))
    article_value = record.get("article")
    article: dict[str, Any] = article_value if isinstance(article_value, dict) else {}
    article_media = article.get("media")
    if isinstance(article_media, list):
        raw_media.extend(item for item in article_media if isinstance(item, dict))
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
            download_value = item.get("download")
            download: dict[str, Any] = download_value if isinstance(download_value, dict) else {}
            local_path = _string(item.get("local_path") or download.get("local_path"))
            if local_path:
                candidate = Path(local_path).expanduser()
                base = media_base_dir.expanduser().resolve() if media_base_dir is not None else None
                if not candidate.is_absolute() and base is not None:
                    candidate = base / candidate
                try:
                    candidate = candidate.resolve(strict=True)
                except OSError:
                    local_path = None
                else:
                    if (
                        base is None
                        or not candidate.is_relative_to(base)
                        or not candidate.is_file()
                    ):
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
                    mime_type=_string(
                        item.get("content_type")
                        or item.get("mime_type")
                        or download.get("content_type")
                    ),
                    width=int(item["width"]) if item.get("width") is not None else None,
                    height=int(item["height"]) if item.get("height") is not None else None,
                    duration_seconds=duration_seconds,
                    alt_text=_media_alt_text(record, item),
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
            resolved_value = item.get("resolved")
            resolved: dict[str, Any] = resolved_value if isinstance(resolved_value, dict) else {}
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
    collection_value = record.get("collection")
    collection_raw: dict[str, Any] = collection_value if isinstance(collection_value, dict) else {}
    collection = _string(record.get("collection_type") or collection_raw.get("type"))
    collections = (collection,) if collection else ("bookmarks",)
    raw_payload = dict(record)
    return SourceBookmark(
        tweet_id=tweet_id,
        canonical_url=canonical_url,
        text=_string(record.get("note_tweet_text") or record.get("text")) or "",
        created_at=_datetime(record.get("created_at")),
        bookmarked_at=_datetime(
            record.get("added_at") or record.get("bookmarked_at") or collection_raw.get("added_at")
        ),
        language=_string(record.get("lang")),
        conversation_id=_string(record.get("conversation_id") or None)
        or _relationship_id(legacy.get("conversation_id_str")),
        in_reply_to_tweet_id=_string(record.get("in_reply_to_tweet_id") or None)
        or _relationship_id(legacy.get("in_reply_to_status_id_str")),
        quoted_tweet_id=_string(record.get("quoted_tweet_id") or None)
        or _relationship_id(legacy.get("quoted_status_id_str")),
        author=author,
        collections=collections,
        media=tuple(media_rows),
        links=tuple(links),
        raw_payload=raw_payload,
        source_adapter="tweetxvault",
        source_revision=_string(collection_raw.get("sort_index") or record.get("sort_index")),
    )


class TweetxvaultSource:
    name = "tweetxvault"

    def __init__(
        self,
        *,
        export_path: Path | None = None,
        executable: str | None = None,
        source_runtime: Path | None = None,
        media_base_dir: Path | None = None,
        browser: str | None = None,
        profile_path: Path | None = None,
        timeout_seconds: float = 60.0,
        page_limit: int = 5,
    ) -> None:
        if export_path is None and not executable and source_runtime is None:
            raise ValueError("tweetxvault source requires export_path or executable")
        self.export_path = export_path
        self.executable = executable
        self.source_runtime = source_runtime.expanduser().absolute() if source_runtime else None
        self.media_base_dir = media_base_dir or Path(user_data_dir("tweetxvault"))
        self.browser = browser
        self.profile_path = profile_path
        self.timeout_seconds = timeout_seconds
        self.article_refresh_outcomes: dict[str, dict[str, Any]] = {}
        self._checkpoint: SourceCursor | None = None
        if not 1 <= page_limit <= 100:
            raise ValueError("page_limit must be between 1 and 100")
        self.page_limit = page_limit
        self.receipt: dict[str, Any] = {
            "mode": "export_file" if export_path else "bounded_live",
            "remote_coverage": "unknown",
            "previous_boundary_reached": "unknown",
            "page_limit": page_limit,
            "stop_reason": "not_started",
            "upstream_embedding": "not_invoked" if export_path else "not_established",
        }

    def _run(self, *args: str) -> str:
        command = [str(self.executable), *args]
        if self.source_runtime is not None:
            package = Path(__file__).parents[1]
            command = [
                str(self.source_runtime / "bin/python"),
                "-I",
                "-S",
                "-B",
                str(package / "source_runtime.py"),
                str(self.source_runtime),
                str(package / "source-base-lock.txt"),
            ]
            if self.browser == "helium" or Path(self.executable or "").name == "tweetxvault-helium":
                command.append("--helium")
            command.extend(args)
        try:
            result = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
            return str(getattr(result, "stdout", "")) + "\n" + str(getattr(result, "stderr", ""))
        except subprocess.TimeoutExpired as exc:
            action = " ".join(args[:2])
            raise RuntimeError(f"tweetxvault {action} timed out") from exc
        except subprocess.CalledProcessError as exc:
            if self.source_runtime is not None:
                raise RuntimeError(
                    "isolated source runtime operation failed; upstream outcome unknown"
                ) from exc
            action = " ".join(args[:2])
            raise RuntimeError(
                f"tweetxvault {action} failed (exit {exc.returncode}); "
                "authentication not established; no automatic account recovery"
            ) from exc

    def _export(self) -> tuple[Path, bool]:
        if self.export_path is not None:
            return self.export_path.expanduser(), False
        help_text = self._run("sync", "bookmarks", "--help")
        if "--backfill" not in help_text or "--limit" not in help_text:
            raise RuntimeError(
                "tweetxvault lacks required bounded-sync capabilities; no sync attempted"
            )
        if self.source_runtime is None and "--skip-embed" not in help_text:
            raise RuntimeError("tweetxvault cannot disable automatic embedding; no sync attempted")
        sync_args = [
            "sync",
            "bookmarks",
            "--skip-enrich",
            "--skip-articles",
            "--skip-media",
            "--skip-unfurl",
            "--skip-threads",
            "--backfill",
            "--limit",
            str(self.page_limit),
        ]
        if self.source_runtime is None:
            sync_args.insert(3, "--skip-embed")
        if self.browser:
            sync_args.extend(("--browser", self.browser))
        if self.profile_path is not None:
            sync_args.extend(("--profile-path", str(self.profile_path.expanduser())))
        self.receipt["upstream_embedding"] = (
            "unavailable_in_isolated_runtime" if self.source_runtime else "disabled_by_public_flag"
        )
        if self.source_runtime:
            self.receipt["source_runtime_manifest_sha256"] = hashlib.sha256(
                (self.source_runtime / "source-runtime.json").read_bytes()
            ).hexdigest()
            self.receipt["source_runtime_lock_sha256"] = hashlib.sha256(
                (Path(__file__).parents[1] / "source-base-lock.txt").read_bytes()
            ).hexdigest()
        output = self._run(*sync_args)
        stops = re.findall(
            r"stop=(continue|limit|empty|duplicate|head-complete|backfill-complete)\b", output
        )
        pages = re.findall(r"page (\d+),", output)
        self.receipt.update(
            {
                "stop_reason": stops[-1] if stops else "unknown",
                "pages_reported": len(pages),
                "traversal": "reported_end"
                if stops and stops[-1] in {"head-complete", "backfill-complete"}
                else "partial_or_unknown",
            }
        )
        return self._export_current()

    def _export_current(self) -> tuple[Path, bool]:
        temp_dir = Path(tempfile.mkdtemp(prefix="xbookmark-tweetxvault-"))
        out = temp_dir / "xbookmark-tweetxvault-export.json"
        try:
            self._run("export", "json", "--collection", "bookmarks", "--out", str(out))
        except BaseException:
            out.unlink(missing_ok=True)
            temp_dir.rmdir()
            raise
        return out, True

    def hydrate_articles(self, tweet_ids: list[str], *, budget: int = 10) -> list[SourceBookmark]:
        if (
            not tweet_ids
            or len(tweet_ids) > budget
            or budget > 10
            or not all(item.isdecimal() for item in tweet_ids)
        ):
            raise ValueError("select 1 to 10 numeric post IDs within the explicit article budget")
        if self.export_path is not None or (not self.executable and self.source_runtime is None):
            raise ValueError(
                "article hydration requires the configured executable; export files are offline"
            )
        help_text = self._run("articles", "refresh", "--help")
        if "--limit" not in help_text:
            raise RuntimeError("tweetxvault lacks selected article refresh capability")
        args = ["articles", "refresh", *tweet_ids, "--limit", str(len(tweet_ids))]
        if self.browser:
            args.extend(("--browser", self.browser))
        if self.profile_path is not None:
            args.extend(("--profile-path", str(self.profile_path.expanduser())))
        self.article_refresh_outcomes = {
            item: {
                "status": "unknown",
                "attempted_at": datetime.now(UTC).isoformat(),
                "body_observation": "cached_export",
            }
            for item in tweet_ids
        }
        output = self._run(*args)
        summaries = re.findall(r"articles: (\d+) processed, (\d+) refreshed, (\d+) failed", output)
        failed_ids = set(re.findall(r"article (\d+): failed \(", output)) & set(tweet_ids)
        if len(summaries) == 1:
            processed, refreshed, failed = map(int, summaries[0])
            if processed == len(tweet_ids) and refreshed + failed == processed:
                if failed == processed:
                    failed_ids = set(tweet_ids)
                for item, result in self.article_refresh_outcomes.items():
                    if item in failed_ids:
                        result["status"] = "failed"
                    elif failed == 0 or len(failed_ids) == failed:
                        result.update(status="refreshed", body_observation="refreshed_export")
        for item in failed_ids:
            self.article_refresh_outcomes[item]["status"] = "failed"
        path, _ = self._export_current()
        try:
            rows, _digest = _load_records(path)
            selected = set(tweet_ids)
            return [
                normalize_tweetxvault_record(row, media_base_dir=self.media_base_dir)
                for row in rows
                if str(row.get("tweet_id") or row.get("id") or row.get("id_str")) in selected
            ]
        finally:
            path.unlink(missing_ok=True)
            path.parent.rmdir()

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        path, temporary = self._export()
        try:
            rows, digest = _load_records(path)
            checkpoint = f"7:{digest}"
            self.receipt.update(
                {
                    "export_rows": len(rows),
                    "export_digest": digest,
                    "stop_reason": self.receipt.get("stop_reason")
                    if temporary
                    else "export_import_only",
                }
            )
            if cursor is not None and cursor.value == checkpoint:
                self._checkpoint = cursor
                return
            for row in rows:
                yield normalize_tweetxvault_record(row, media_base_dir=self.media_base_dir)
            self._checkpoint = SourceCursor(value=checkpoint)
        finally:
            if temporary:
                path.unlink(missing_ok=True)
                path.parent.rmdir()

    def checkpoint(self) -> SourceCursor | None:
        return self._checkpoint
