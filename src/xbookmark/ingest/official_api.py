from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import httpx

from xbookmark.enrich.links import retry_delay
from xbookmark.models import SourceAuthor, SourceBookmark, SourceCursor, SourceLink, SourceMedia


def _datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _video_url(media: dict[str, Any]) -> str | None:
    variants = media.get("variants")
    if isinstance(variants, list):
        mp4 = [
            item
            for item in variants
            if isinstance(item, dict)
            and item.get("url")
            and str(item.get("content_type", "")).lower() == "video/mp4"
        ]
        if mp4:
            best = max(mp4, key=lambda item: int(item.get("bit_rate") or 0))
            return str(best["url"])
    value = media.get("url") or media.get("preview_image_url")
    return str(value) if value else None


class OfficialXAPISource:
    """Read-only bookmark adapter for X API v2 user OAuth tokens."""

    name = "official_api"
    TWEET_FIELDS = ",".join(
        [
            "attachments",
            "author_id",
            "conversation_id",
            "created_at",
            "entities",
            "lang",
            "note_tweet",
            "referenced_tweets",
        ]
    )
    USER_FIELDS = "description,name,profile_image_url,url,username"
    MEDIA_FIELDS = "duration_ms,height,media_key,preview_image_url,type,url,variants,width"
    EXPANSIONS = "author_id,attachments.media_keys,referenced_tweets.id"

    def __init__(
        self,
        *,
        user_id: str,
        access_token: str,
        client: httpx.Client | None = None,
        base_url: str = "https://api.x.com",
        max_pages: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not user_id:
            raise ValueError("X API user ID is required")
        if not access_token:
            raise ValueError("X API user access token is required")
        self.user_id = user_id
        self.access_token = access_token
        self.client = client or httpx.Client(base_url=base_url, timeout=30.0)
        self._checkpoint: SourceCursor | None = None
        if not 1 <= max_pages <= 100:
            raise ValueError("max_pages must be between 1 and 100")
        self.max_pages = max_pages
        self.sleep = sleep
        self.receipt: dict[str, Any] = {
            "mode": "bounded_live",
            "previous_boundary_reached": "unknown",
            "remote_coverage": "unknown",
            "stop_reason": "not_started",
            "page_limit": max_pages,
        }

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        token = cursor.value if cursor is not None else None
        deadline = time.monotonic() + 60
        seen_tokens: set[str] = set()
        pages = 0
        while True:
            params: dict[str, str | int] = {
                "max_results": 100,
                "tweet.fields": self.TWEET_FIELDS,
                "user.fields": self.USER_FIELDS,
                "media.fields": self.MEDIA_FIELDS,
                "expansions": self.EXPANSIONS,
            }
            if token:
                params["pagination_token"] = token
            for attempt in range(3):
                if time.monotonic() >= deadline:
                    raise RuntimeError("official API foreground time budget exceeded")
                try:
                    response = self.client.get(
                        f"/2/users/{self.user_id}/bookmarks",
                        headers={"Authorization": f"Bearer {self.access_token}"},
                        params=params,
                    )
                    if response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                        if response.is_error:
                            raise RuntimeError(
                                f"official API HTTP {response.status_code}; no checkpoint committed"
                            )
                        break
                    delay = retry_delay(response.headers.get("retry-after"))
                    if delay is not None and delay > 5:
                        raise RuntimeError(
                            "official API retry-after exceeds foreground wait budget; retry later"
                        )
                    if delay is None:
                        delay = float(2**attempt)
                    self.sleep(delay)
                except httpx.TransportError:
                    if attempt == 2:
                        raise RuntimeError(
                            "official API transport failure; no checkpoint committed"
                        ) from None
                    self.sleep(float(2**attempt))
            pages += 1
            payload = response.json()
            includes = payload.get("includes") if isinstance(payload, dict) else {}
            includes = includes if isinstance(includes, dict) else {}
            users = {
                str(item.get("id")): item
                for item in includes.get("users", [])
                if isinstance(item, dict) and item.get("id")
            }
            media_by_key = {
                str(item.get("media_key")): item
                for item in includes.get("media", [])
                if isinstance(item, dict) and item.get("media_key")
            }
            data = payload.get("data", []) if isinstance(payload, dict) else []
            if not isinstance(data, list):
                raise ValueError("X bookmarks API returned invalid data")
            for tweet in data:
                if not isinstance(tweet, dict):
                    continue
                tweet_id = str(tweet.get("id") or "")
                if not tweet_id:
                    continue
                author_raw = users.get(str(tweet.get("author_id")), {})
                username = str(author_raw.get("username") or "unknown")
                author = SourceAuthor(
                    author_id=str(tweet.get("author_id") or author_raw.get("id") or "unknown"),
                    username=username,
                    display_name=str(author_raw.get("name") or username),
                    bio=str(author_raw["description"]) if author_raw.get("description") else None,
                    profile_url=str(author_raw["url"]) if author_raw.get("url") else None,
                    avatar_url=str(author_raw["profile_image_url"])
                    if author_raw.get("profile_image_url")
                    else None,
                )

                media: list[SourceMedia] = []
                attachments = tweet.get("attachments")
                keys = attachments.get("media_keys", []) if isinstance(attachments, dict) else []
                for key in keys if isinstance(keys, list) else []:
                    item = media_by_key.get(str(key))
                    if item is None:
                        continue
                    source_url = _video_url(item)
                    if not source_url:
                        continue
                    duration_ms = item.get("duration_ms")
                    media.append(
                        SourceMedia(
                            media_id=str(item.get("media_key") or key),
                            media_type=str(item.get("type") or "unknown"),
                            source_url=source_url,
                            width=int(item["width"]) if item.get("width") is not None else None,
                            height=int(item["height"]) if item.get("height") is not None else None,
                            duration_seconds=float(duration_ms) / 1000.0
                            if duration_ms is not None
                            else None,
                        )
                    )

                links: list[SourceLink] = []
                entities = tweet.get("entities")
                raw_urls = (
                    list(entities.get("urls", []))
                    if isinstance(entities, dict) and isinstance(entities.get("urls", []), list)
                    else []
                )
                note = tweet.get("note_tweet")
                note_entities = note.get("entities") if isinstance(note, dict) else None
                if isinstance(note_entities, dict) and isinstance(note_entities.get("urls"), list):
                    raw_urls.extend(note_entities["urls"])
                seen: set[str] = set()
                for item in raw_urls if isinstance(raw_urls, list) else []:
                    if not isinstance(item, dict):
                        continue
                    url = item.get("expanded_url") or item.get("unwound_url") or item.get("url")
                    if not url or str(url) in seen:
                        continue
                    seen.add(str(url))
                    links.append(
                        SourceLink(
                            url=str(url),
                            display_url=str(item["display_url"])
                            if item.get("display_url")
                            else None,
                        )
                    )

                raw_payload = dict(tweet)
                raw_payload["_includes"] = {
                    "author": author_raw,
                    "media": [media_by_key[str(key)] for key in keys if str(key) in media_by_key],
                }
                yield SourceBookmark(
                    tweet_id=tweet_id,
                    canonical_url=f"https://x.com/{username}/status/{tweet_id}",
                    text=str(
                        (tweet.get("note_tweet") or {}).get("text") or tweet.get("text") or ""
                    ),
                    created_at=_datetime(tweet.get("created_at")),
                    language=str(tweet["lang"]) if tweet.get("lang") else None,
                    conversation_id=str(tweet["conversation_id"])
                    if tweet.get("conversation_id")
                    else None,
                    author=author,
                    collections=("bookmarks",),
                    media=tuple(media),
                    links=tuple(links),
                    raw_payload=raw_payload,
                    source_adapter=self.name,
                )

            meta = payload.get("meta") if isinstance(payload, dict) else {}
            next_token = meta.get("next_token") if isinstance(meta, dict) else None
            self._checkpoint = SourceCursor(value=str(next_token)) if next_token else None
            self.receipt.update(
                {
                    "pages_reported": pages,
                    "stop_reason": "end" if not next_token else "limit",
                    "traversal": "reported_end" if not next_token else "partial",
                }
            )
            if not next_token:
                break
            if str(next_token) in seen_tokens or str(next_token) == token:
                raise ValueError("official API repeated pagination cursor; no checkpoint committed")
            seen_tokens.add(str(next_token))
            if pages >= self.max_pages:
                break
            token = str(next_token)

    def checkpoint(self) -> SourceCursor | None:
        return self._checkpoint
