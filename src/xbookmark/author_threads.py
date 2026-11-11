"""Bounded, on-inspection author thread reading. Never imports replies as bookmarks."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from xbookmark.config import Settings
    from xbookmark.db import ArchiveDB


def canonical_json_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


VERSION = 2
CACHE_AGE = timedelta(hours=24)
MAX_PAGES = 6
MAX_POSTS = 60


class ThreadSourceUnavailable(RuntimeError):
    """The configured runtime cannot perform this optional reader action."""


PageFetcher = Callable[[str, str | None], Awaitable[dict[str, Any]]]


def _valid_id(value: Any) -> str | None:
    return str(value) if value and str(value) not in {"unknown", "None"} else None


def _entries(payload: Any) -> list[dict[str, Any]]:
    """Only timeline entries, not recursively embedded quoted/retweeted tweet objects."""
    if isinstance(payload, dict):
        if "entryId" in payload and "content" in payload:
            return [payload]
        if payload.get("type") == "TimelineAddToModule" and isinstance(
            payload.get("moduleItems"), list
        ):
            return [{"content": {"items": payload["moduleItems"]}}]
        return [entry for value in payload.values() for entry in _entries(value)]
    if isinstance(payload, list):
        return [entry for value in payload for entry in _entries(value)]
    return []


def parse_page(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str], bool]:
    posts: list[dict[str, Any]] = []
    cursors: list[str] = []
    other_cursors = False
    for entry in _entries(payload):
        content = entry.get("content", {})
        items = [content.get("itemContent", {})]
        items += [
            item.get("item", {}).get("itemContent", {})
            for item in content.get("items", [])
            if isinstance(item, dict)
        ]
        for item in [content, *items]:
            cursor_type = item.get("cursorType")
            if cursor_type in {"Bottom", "ShowMoreThreads"} and isinstance(item.get("value"), str):
                cursors.append(item["value"])
            elif cursor_type and cursor_type != "Top":
                other_cursors = True
        for item in items:
            if item.get("promotedMetadata"):
                continue
            result = item.get("tweet_results", {}).get("result", {})
            if result.get("__typename") == "TweetWithVisibilityResults":
                result = result.get("tweet", {})
            legacy = result.get("legacy", {})
            if not result.get("rest_id") or not legacy or legacy.get("retweeted_status_result"):
                continue
            user = result.get("core", {}).get("user_results", {}).get("result", {})
            author_id = _valid_id(user.get("rest_id") or legacy.get("user_id_str"))
            handle = user.get("core", {}).get("screen_name") or user.get("legacy", {}).get(
                "screen_name", "unknown"
            )
            note = result.get("note_tweet", {}).get("note_tweet_results", {}).get("result", {})
            text = note.get("text") or legacy.get("full_text") or ""
            links = []
            for entity in [legacy.get("entities", {}), note.get("entity_set", {})]:
                for link in entity.get("urls", []):
                    url = link.get("expanded_url") or link.get("url")
                    if isinstance(url, str) and url.startswith(("https://", "http://")):
                        links.append(url)
            tweet_id = str(result["rest_id"])
            posts.append(
                {
                    "tweet_id": tweet_id,
                    "author_id": author_id,
                    "author_username": handle,
                    "canonical_url": f"https://x.com/i/status/{tweet_id}",
                    "text": text,
                    "created_at": legacy.get("created_at"),
                    "conversation_id": _valid_id(legacy.get("conversation_id_str")),
                    "in_reply_to_tweet_id": _valid_id(legacy.get("in_reply_to_status_id_str")),
                    "quoted_tweet_id": _valid_id(legacy.get("quoted_status_id_str")),
                    "reply_count": legacy.get("reply_count"),
                    "links": list(dict.fromkeys(links)),
                    "source_hash": canonical_json_hash(result),
                }
            )
    return posts, list(dict.fromkeys(cursors)), other_cursors


def connected_posts(root_id: str, author_id: str, posts: dict[str, dict[str, Any]]) -> list[str]:
    """Parent-before-child traversal; identity and an unbroken self-reply path are required."""
    if root_id not in posts or posts[root_id]["author_id"] != author_id:
        return []
    ordered = [root_id]
    seen = {root_id}
    for parent_id in ordered:
        children = sorted(
            (
                p
                for p in posts.values()
                if p["author_id"] == author_id
                and p["in_reply_to_tweet_id"] == parent_id
                and p["tweet_id"] not in seen
                and (
                    not p["conversation_id"]
                    or not posts[root_id]["conversation_id"]
                    or p["conversation_id"] == posts[root_id]["conversation_id"]
                )
            ),
            key=lambda p: (int(p["tweet_id"]) if p["tweet_id"].isdigit() else 0, p["tweet_id"]),
        )
        for child in children:
            seen.add(child["tweet_id"])
            ordered.append(child["tweet_id"])
    return ordered


async def traverse(
    root_id: str,
    author_id: str,
    fetch: PageFetcher,
    *,
    max_pages: int = MAX_PAGES,
    max_posts: int = MAX_POSTS,
    timeout_seconds: float = 80.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    pending: list[tuple[str, str | None]] = [(root_id, None)]
    visited: set[tuple[str, str | None]] = set()
    posts: dict[str, dict[str, Any]] = {}
    pages: list[dict[str, Any]] = []
    ordered: list[str] = []
    stop_reason = "visible_pages_exhausted"
    other_cursors = False
    repeated_cursor = False
    error_type: str | None = None
    while pending and len(visited) < max_pages and len(ordered) < max_posts:
        focal, cursor = pending.pop(0)
        key = (focal, cursor)
        if key in visited:
            repeated_cursor = True
            continue
        visited.add(key)
        try:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError
            payload = await asyncio.wait_for(fetch(focal, cursor), timeout=remaining)
            batch, cursors, other = parse_page(payload)
        except TimeoutError:
            stop_reason = "timeout"
            error_type = "TimeoutError"
            break
        except Exception as exc:
            # URLs, headers, cookies and exception strings can contain authentication data.
            error_type = type(exc).__name__
            stop_reason = "fetch_failed"
            break
        pages.append(
            {
                "focal_tweet_id": focal,
                "paginated": cursor is not None,
                "response_hash": canonical_json_hash(payload),
            }
        )
        if cursor is None and not any(p["tweet_id"] == focal for p in batch):
            stop_reason = "focal_unavailable"
            break
        if any(
            (p["tweet_id"] == root_id and p["author_id"] != author_id)
            or (p["tweet_id"] in posts and posts[p["tweet_id"]]["author_id"] != p["author_id"])
            for p in batch
        ):
            stop_reason = "author_identity_mismatch"
            break
        posts.update({p["tweet_id"]: p for p in batch})
        ordered = connected_posts(root_id, author_id, posts)
        other_cursors = other_cursors or other
        # Inspect terminal self-replies before paging through audience replies.
        parents = {posts[p]["in_reply_to_tweet_id"] for p in ordered}
        leaves = [
            p
            for p in ordered
            if p != root_id
            and p not in parents
            and posts[p]["reply_count"] != 0
            and (p, None) not in visited
        ]
        pending = [(p, None) for p in leaves if (p, None) not in pending] + pending
        for token in cursors:
            if (focal, token) in visited:
                repeated_cursor = True
            elif (focal, token) not in pending:
                pending.append((focal, token))
    if stop_reason == "visible_pages_exhausted":
        if len(ordered) >= max_posts:
            stop_reason = "post_limit"
        elif pending:
            stop_reason = "page_limit"
        elif repeated_cursor:
            stop_reason = "repeated_cursor"
        elif other_cursors:
            stop_reason = "unsupported_cursor"
    selected = [posts[p] for p in ordered[:max_posts]]
    selected_ids = {p["tweet_id"] for p in selected}
    unlinked = sum(
        1
        for p in posts.values()
        if p["author_id"] == author_id and p["tweet_id"] not in selected_ids
    )
    return {
        "version": VERSION,
        "root_tweet_id": root_id,
        "author_id": author_id,
        "fetched_at": datetime.now(UTC).isoformat(),
        "source": "tweetxvault/TweetDetail",
        "status": "partial" if stop_reason != "visible_pages_exhausted" else "observed",
        "stop_reason": stop_reason,
        "exhaustive": False,
        "coverage_note": "Visible bounded self-reply paths only. Deleted, hidden, inaccessible, "
        "ranked-out replies and author replies through other users may be absent.",
        "max_pages": max_pages,
        "max_posts": max_posts,
        "pages_fetched": len(pages),
        "pages_attempted": len(visited),
        "unlinked_author_posts": unlinked,
        "unsupported_cursors_seen": other_cursors,
        "error_type": error_type,
        "pages": pages,
        "posts": selected,
    }


async def _live_thread(root_id: str, author_id: str, settings: Settings) -> dict[str, Any]:
    """Use the installed tweetxvault reader and its existing account configuration."""
    if settings.tweetxvault_source_runtime is not None:
        return await asyncio.to_thread(_isolated_thread, root_id, author_id, settings)
    if find_spec("tweetxvault") is None:
        raise ThreadSourceUnavailable("thread_reader_not_installed")
    deadline = (
        asyncio.get_running_loop().time() + min(settings.tweetxvault_timeout_seconds, 90.0) - 1.0
    )
    if settings.tweetxvault_browser == "helium":
        import runpy

        compat = runpy.run_path(str(Path(__file__).with_name("helium.py")))
        compat["install_helium_support"]()
    config_mod = import_module("tweetxvault.config")
    auth_mod = import_module("tweetxvault.auth")
    base = import_module("tweetxvault.client.base")
    timeline = import_module("tweetxvault.client.timelines")
    queries = import_module("tweetxvault.query_ids")
    utils = import_module("tweetxvault.utils")
    config, paths = config_mod.load_config()
    if settings.tweetxvault_browser:
        config.auth.browser = settings.tweetxvault_browser
    if settings.tweetxvault_profile_path:
        config.auth.browser_profile_path = str(settings.tweetxvault_profile_path.expanduser())
    auth = auth_mod.resolve_auth_bundle(config)
    store = queries.QueryIdStore(paths)
    ids = await utils.resolve_query_ids(
        store, ["TweetDetail"], force_refresh=not store.is_fresh(), transport=None
    )
    client = base.build_async_client(auth, timeout=min(config.sync.timeout, 30.0))
    pacer = base.AdaptiveRequestPacer(max(1.0, config.sync.detail_delay))
    attempted = 0

    async def fetch(focal: str, cursor: str | None) -> dict[str, Any]:
        nonlocal attempted
        await pacer.wait(attempted=attempted)
        attempted += 1
        url = httpx.URL(timeline.build_tweet_detail_url(ids["TweetDetail"], focal))
        variables = json.loads(url.params["variables"])
        variables["includePromotedContent"] = False
        if cursor:
            variables["cursor"] = cursor
        url = url.copy_set_param("variables", json.dumps(variables, separators=(",", ":")))
        # Stop on access/rate failure, rather than retrying or changing account/network route.
        response = await timeline.fetch_page(client, str(url), config.sync, max_retries=0)
        pacer.observe(response)
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Unexpected TweetDetail response")
        return payload

    try:
        return await traverse(
            root_id,
            author_id,
            fetch,
            timeout_seconds=max(0.001, deadline - asyncio.get_running_loop().time()),
        )
    finally:
        await client.aclose()


def inspect_author_thread(
    db: ArchiveDB,
    detail: dict[str, Any],
    settings: Settings,
    *,
    refresh: bool = False,
    offline: bool = False,
) -> dict[str, Any]:
    root_id = str(detail["tweet_id"])
    document_id = f"author-thread:{root_id}"
    row = db.connection.execute(
        "SELECT provenance_json FROM documents WHERE document_id = ? AND active=1", (document_id,)
    ).fetchone()
    cached = json.loads(row["provenance_json"]) if row else None
    author_id = _valid_id(detail.get("author", {}).get("author_id"))
    input_hash = canonical_json_hash(detail.get("raw_payload", {}))
    if cached and (
        cached.get("version") != VERSION
        or cached.get("author_id") != author_id
        or cached.get("root_tweet_id") != root_id
        or cached.get("input_hash") != input_hash
    ):
        cached = None
    if cached and cached.get("version") == VERSION:
        age = datetime.now(UTC) - datetime.fromisoformat(cached["fetched_at"])
        if offline or (not refresh and age < CACHE_AGE):
            return {**cached, "cache": "cached", "cache_age_seconds": int(age.total_seconds())}
    unavailable = {
        "root_tweet_id": root_id,
        "posts": [],
        "exhaustive": False,
        "status": "unavailable",
        "cache": "none",
    }
    if offline:
        return {**unavailable, "stop_reason": "not_cached"}
    if settings.source_adapter != "tweetxvault" or settings.tweetxvault_export_path is not None:
        return {**unavailable, "stop_reason": "live_source_not_configured"}
    author_id = _valid_id(detail.get("author", {}).get("author_id"))
    if not author_id:
        return {**unavailable, "stop_reason": "author_identity_unavailable"}
    try:
        result = asyncio.run(
            asyncio.wait_for(
                _live_thread(root_id, author_id, settings),
                timeout=min(settings.tweetxvault_timeout_seconds, 90.0),
            )
        )
    except Exception as exc:
        missing_socks = (
            isinstance(exc, ImportError) and "socksio" in str(exc) and find_spec("socksio") is None
        )
        reason = (
            str(exc)
            if isinstance(exc, ThreadSourceUnavailable)
            else "missing_socksio"
            if missing_socks
            else "fetch_failed"
        )
        result = {**unavailable, "stop_reason": reason, "error_type": type(exc).__name__}
    if not result["posts"]:
        if cached:
            return {
                **cached,
                "cache": "stale",
                "latest_attempt": {
                    "status": result["status"],
                    "stop_reason": result["stop_reason"],
                    "error_type": result.get("error_type"),
                    "attempted_at": datetime.now(UTC).isoformat(),
                },
            }
        return result
    result["input_hash"] = input_hash
    # Refresh can expose fewer replies; retain earlier evidence separately, never call it fresh.
    if cached:
        new_ids = {p["tweet_id"] for p in result["posts"]}
        history = {p["tweet_id"]: p for p in cached.get("previously_observed_posts", [])}
        history.update(
            {p["tweet_id"]: {**p, "observed_at": cached["fetched_at"]} for p in cached["posts"]}
        )
        result["previously_observed_posts"] = [
            p for id_, p in history.items() if id_ not in new_ids
        ]
    text = "\n\n".join(
        f"{p['canonical_url']}\n{p['text']}\n" + "\n".join(p["links"]) for p in result["posts"]
    )
    db.upsert_document(
        document_id,
        root_id,
        "author_thread",
        text,
        result,
        canonical_json_hash({"posts": result["posts"]}),
    )
    return {**result, "cache": "fresh"}


def bounded_thread_evidence(
    result: dict[str, Any], *, offset: int = 0, max_chars: int = 8000
) -> dict[str, Any]:
    """Bound inspected text separately from historical thread bodies and raw payloads."""
    from xbookmark.evidence import redacted

    output = dict(redacted(result))
    historical = output.pop("previously_observed_posts", [])
    output["previously_observed_post_count"] = len(historical)
    remaining = max_chars
    bounded = []
    for post in output.get("posts", [])[:MAX_POSTS]:
        item = dict(post)
        text = str(item.get("text", ""))
        item["text"] = text[offset : offset + remaining]
        remaining -= len(item["text"])
        item["offset"] = offset
        item["next_offset"] = offset + len(item["text"])
        item["has_more"] = item["next_offset"] < len(text)
        item["offset_basis"] = "sanitized_text"
        bounded.append(item)
    output["posts"] = bounded
    return output


def _isolated_thread(root_id: str, author_id: str, settings: Settings) -> dict[str, Any]:
    runtime = settings.tweetxvault_source_runtime
    assert runtime is not None
    runtime = runtime.expanduser().absolute()
    package = Path(__file__).parent
    args = [
        str(runtime / "bin/python"),
        "-I",
        "-S",
        "-B",
        str(package / "source_runtime.py"),
        str(runtime),
        str(package / "source-base-lock.txt"),
        "thread",
        "read",
        root_id,
        author_id,
        "--timeout",
        str(min(settings.tweetxvault_timeout_seconds, 90.0)),
    ]
    if settings.tweetxvault_browser:
        args += ["--browser", settings.tweetxvault_browser]
    if settings.tweetxvault_profile_path:
        args += ["--profile-path", str(settings.tweetxvault_profile_path.expanduser())]
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            check=True,
            timeout=min(settings.tweetxvault_timeout_seconds, 90.0),
        )
        result = json.loads(completed.stdout)
        if not isinstance(result, dict) or not isinstance(result.get("posts"), list):
            raise ValueError("invalid thread result")
        return result
    except (subprocess.SubprocessError, ValueError):
        raise ThreadSourceUnavailable("isolated_thread_read_failed") from None
