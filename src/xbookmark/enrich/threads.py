from __future__ import annotations

from xbookmark.db import ArchiveDB
from xbookmark.provenance import canonical_json_hash


def build_thread_document(db: ArchiveDB, tweet_id: str) -> str:
    with db.connection:
        db.connection.execute("UPDATE schema_meta SET value=value WHERE key='version'")
        detail = db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        conversation_id = str(detail.get("conversation_id") or tweet_id)
        posts = db.get_thread(tweet_id)
        if not posts:
            raise KeyError(f"thread not found for {tweet_id}")
        lines = [f"@{post['author']['username']}: {post['text']}" for post in posts]
        text = "\n\n".join(lines)
        document_id = f"thread:{conversation_id}:{tweet_id}"
        content_hash = canonical_json_hash(
            {
                "conversation_id": conversation_id,
                "posts": [post["tweet_id"] for post in posts],
                "text": text,
            }
        )
        db.upsert_document(
            document_id,
            tweet_id,
            "thread",
            text,
            {
                "conversation_id": conversation_id,
                "tweet_ids": [post["tweet_id"] for post in posts],
                "evidence_status": "partial",
                "scope": "known archived members only",
                "full_source_verified": False,
            },
            content_hash,
            commit=False,
        )
        return document_id
