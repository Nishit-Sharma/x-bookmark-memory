from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from typer.testing import CliRunner

from xbookmark.author_threads import inspect_author_thread, parse_page, traverse
from xbookmark.cli import app
from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.models import SearchQuery, SourceAuthor, SourceBookmark


def tweet(
    id_: str, parent: str | None = None, author: str = "author-1", **extra: Any
) -> dict[str, Any]:
    return {
        "rest_id": id_,
        "legacy": {
            "full_text": f"post {id_}",
            "conversation_id_str": "100",
            "in_reply_to_status_id_str": parent,
            "reply_count": 0,
            **extra,
        },
        "core": {
            "user_results": {"result": {"rest_id": author, "core": {"screen_name": "same_handle"}}}
        },
    }


def page(*tweets: dict[str, Any], cursor: str | None = None) -> dict[str, Any]:
    entries = [
        {
            "entryId": f"tweet-{t['rest_id']}",
            "content": {"itemContent": {"tweet_results": {"result": t}}},
        }
        for t in tweets
    ]
    if cursor:
        entries.append(
            {"entryId": "cursor-bottom", "content": {"cursorType": "Bottom", "value": cursor}}
        )
    return {"data": {"instructions": [{"entries": entries}]}}


class AuthorThreadTests(unittest.TestCase):
    def run_pages(self, pages: dict[tuple[str, str | None], Any], **kwargs: Any) -> dict[str, Any]:
        async def fetch(id_: str, cursor: str | None) -> dict[str, Any]:
            value = pages[(id_, cursor)]
            if isinstance(value, Exception):
                raise value
            assert isinstance(value, dict)
            return value

        return asyncio.run(traverse("100", "author-1", fetch, **kwargs))

    def test_chain_identity_quotes_unrelated_and_order(self) -> None:
        root = tweet("100")
        root["quoted_status_result"] = {"result": tweet("900", "100")}
        data = self.run_pages(
            {
                ("100", None): page(
                    tweet("102", "101"),
                    tweet("101", "100"),
                    root,
                    tweet("201", "100", "other"),
                    tweet("202", "201"),
                    tweet("999", "missing"),
                    tweet("300", "100", conversation_id_str="different"),
                )
            }
        )
        self.assertEqual([p["tweet_id"] for p in data["posts"]], ["100", "101", "102"])
        self.assertFalse(data["exhaustive"])
        self.assertEqual(data["unlinked_author_posts"], 3)

    def test_long_text_links_and_quote_are_separate(self) -> None:
        t = tweet("100", quoted_status_id_str="999")
        t["note_tweet"] = {
            "note_tweet_results": {
                "result": {
                    "text": "full note",
                    "entity_set": {"urls": [{"expanded_url": "https://example.com/skill"}]},
                }
            }
        }
        posts, _, _ = parse_page(page(t))
        self.assertEqual(posts[0]["text"], "full note")
        self.assertEqual(posts[0]["links"], ["https://example.com/skill"])
        self.assertEqual(posts[0]["quoted_tweet_id"], "999")

    def test_follow_leaf_and_paginate(self) -> None:
        data = self.run_pages(
            {
                ("100", None): page(tweet("100"), tweet("101", "100", reply_count=1), cursor="a"),
                ("101", None): page(tweet("101", "100"), tweet("102", "101")),
                ("100", "a"): page(tweet("103", "100")),
            }
        )
        self.assertEqual([p["tweet_id"] for p in data["posts"]], ["100", "101", "103", "102"])
        self.assertEqual(data["pages_fetched"], 3)
        self.assertEqual(data["stop_reason"], "visible_pages_exhausted")
        self.assertTrue(all("cursor" not in item for item in data["pages"]))

    def test_orphan_connected_by_later_page(self) -> None:
        data = self.run_pages(
            {
                ("100", None): page(tweet("100"), tweet("102", "101"), cursor="a"),
                ("100", "a"): page(tweet("101", "100")),
            }
        )
        self.assertEqual([p["tweet_id"] for p in data["posts"]], ["100", "101", "102"])

    def test_repeated_cursor_and_limits(self) -> None:
        data = self.run_pages(
            {
                ("100", None): page(tweet("100"), cursor="a"),
                ("100", "a"): page(tweet("101", "100"), cursor="a"),
            }
        )
        self.assertEqual(data["stop_reason"], "repeated_cursor")
        limited = self.run_pages({("100", None): page(tweet("100"), cursor="a")}, max_pages=1)
        self.assertEqual(limited["stop_reason"], "page_limit")
        limited = self.run_pages(
            {("100", None): page(tweet("100"), tweet("101", "100"))}, max_posts=1
        )
        self.assertEqual(len(limited["posts"]), 1)
        self.assertEqual(limited["stop_reason"], "post_limit")

    def test_error_after_first_page_keeps_partial_and_redacts(self) -> None:
        data = self.run_pages(
            {
                ("100", None): page(tweet("100"), cursor="a"),
                ("100", "a"): RuntimeError("secret-cookie"),
            }
        )
        self.assertEqual(data["stop_reason"], "fetch_failed")
        self.assertEqual(len(data["posts"]), 1)
        self.assertNotIn("secret-cookie", json.dumps(data))

    def test_missing_root_and_identity_mismatch(self) -> None:
        data = self.run_pages({("100", None): page(tweet("101", "100"))})
        self.assertEqual(data["stop_reason"], "focal_unavailable")
        self.assertFalse(data["posts"])
        data = self.run_pages({("100", None): page(tweet("100", author="other"))})
        self.assertEqual(data["stop_reason"], "author_identity_mismatch")
        self.assertFalse(data["posts"])

    def test_later_identity_conflict_preserves_validated_posts(self) -> None:
        data = self.run_pages(
            {
                ("100", None): page(tweet("100"), tweet("101", "100"), cursor="a"),
                ("100", "a"): page(tweet("100", author="other")),
            }
        )
        self.assertEqual(data["stop_reason"], "author_identity_mismatch")
        self.assertTrue(all(p["author_id"] == "author-1" for p in data["posts"]))

    def test_timeout_preserves_successful_pages(self) -> None:
        async def fetch(id_: str, cursor: str | None) -> dict[str, Any]:
            if cursor:
                await asyncio.sleep(1)
            return page(tweet("100"), cursor="a")

        data = asyncio.run(traverse("100", "author-1", fetch, timeout_seconds=0.02))
        self.assertEqual(data["stop_reason"], "timeout")
        self.assertEqual([p["tweet_id"] for p in data["posts"]], ["100"])

    def test_module_pagination_visibility_wrapper_and_unsupported_cursor(self) -> None:
        t = tweet("101", "100")
        data = {
            "type": "TimelineAddToModule",
            "moduleItems": [
                {
                    "item": {
                        "itemContent": {
                            "tweet_results": {
                                "result": {"__typename": "TweetWithVisibilityResults", "tweet": t}
                            }
                        }
                    }
                },
                {"item": {"itemContent": {"cursorType": "ShowMore", "value": "opaque"}}},
            ],
        }
        posts, cursors, other = parse_page(data)
        self.assertEqual(posts[0]["tweet_id"], "101")
        self.assertFalse(cursors)
        self.assertTrue(other)

    def test_cache_search_and_no_bookmark_membership_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db = ArchiveDB.open(Path(temp) / "archive.sqlite3")
            db.upsert_source_bookmark(
                SourceBookmark(
                    tweet_id="100",
                    canonical_url="https://x.com/i/status/100",
                    text="hook",
                    author=SourceAuthor(author_id="author-1", username="a", display_name="A"),
                    raw_payload={},
                    source_adapter="tweetxvault",
                )
            )
            detail = db.get_bookmark("100")
            assert detail is not None
            result = self.run_pages(
                {
                    ("100", None): page(
                        tweet("100"), tweet("101", "100", full_text="substantive skill link")
                    )
                }
            )

            async def live(*args: Any) -> dict[str, Any]:
                return result

            settings = Settings(source_adapter="tweetxvault")
            with patch("xbookmark.author_threads._live_thread", side_effect=live) as mocked:
                saved = inspect_author_thread(db, detail, settings)
                cached = inspect_author_thread(db, detail, settings)
                self.assertEqual(mocked.call_count, 1)
            self.assertEqual(saved["cache"], "fresh")
            self.assertEqual(cached["cache"], "cached")
            self.assertIsNone(db.get_bookmark("101"))
            hits = db.search(SearchQuery(text="substantive"), limit=5)
            self.assertEqual([h.tweet_id for h in hits], ["100"])
            self.assertEqual(hits[0].matched_document_kind, "author_thread")
            docs = list(db.iter_documents())
            self.assertTrue(
                any(d.kind == "author_thread" and "substantive" in d.text for d in docs)
            )
            self.assertEqual(
                db.connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0], 1
            )
            with patch("xbookmark.author_threads._live_thread", side_effect=RuntimeError("secret")):
                stale = inspect_author_thread(db, detail, settings, refresh=True)
            self.assertEqual(stale["cache"], "stale")
            self.assertEqual(len(stale["posts"]), 2)
            self.assertNotIn("secret", json.dumps(stale))
            shorter = self.run_pages({("100", None): page(tweet("100"))})

            async def shorter_live(*args: Any) -> dict[str, Any]:
                return dict(shorter)

            with patch("xbookmark.author_threads._live_thread", side_effect=shorter_live):
                first = inspect_author_thread(db, detail, settings, refresh=True)
                second = inspect_author_thread(db, detail, settings, refresh=True)
            self.assertEqual(
                first["previously_observed_posts"], second["previously_observed_posts"]
            )
            self.assertEqual(first["previously_observed_posts"][0]["tweet_id"], "101")
            db.close()

    def test_cli_offline_and_no_thread(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db = ArchiveDB.open(Path(temp) / "archive.sqlite3")
            db.upsert_source_bookmark(
                SourceBookmark(
                    tweet_id="100",
                    canonical_url="https://x.com/i/status/100",
                    text="hook",
                    author=SourceAuthor(author_id="author-1", username="a", display_name="A"),
                    raw_payload={},
                    source_adapter="tweetxvault",
                )
            )
            db.close()
            runner = CliRunner()
            with patch("xbookmark.author_threads._live_thread") as mocked:
                result = runner.invoke(app, ["show", "100", "--data-dir", temp, "--offline"])
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(
                    json.loads(result.output)["author_thread"]["stop_reason"], "not_cached"
                )
                result = runner.invoke(app, ["show", "100", "--data-dir", temp, "--no-thread"])
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertNotIn("author_thread", json.loads(result.output))
                mocked.assert_not_called()

    def test_show_more_threads_fetches_connected_reply(self):
        first = page(tweet("100"))
        first["data"]["instructions"][0]["entries"].append(
            {
                "entryId": "cursor-show-more",
                "content": {"cursorType": "ShowMoreThreads", "value": "next"},
            }
        )
        result = self.run_pages(
            {("100", None): first, ("100", "next"): page(tweet("101", "100"))}
        )
        self.assertEqual([p["tweet_id"] for p in result["posts"]], ["100", "101"])
        self.assertEqual(result["pages_fetched"], 2)
        self.assertEqual(result["stop_reason"], "visible_pages_exhausted")
        self.assertFalse(result["unsupported_cursors_seen"])

    def test_unknown_cursor_still_reports_partial(self):
        first = page(tweet("100"))
        first["data"]["instructions"][0]["entries"].append(
            {
                "entryId": "cursor-future",
                "content": {"cursorType": "FutureUnknown", "value": "next"},
            }
        )
        result = self.run_pages({("100", None): first})
        self.assertEqual(result["stop_reason"], "unsupported_cursor")
        self.assertEqual(result["pages_fetched"], 1)


if __name__ == "__main__":
    unittest.main()
