import json
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.ingest.tweetxvault import TweetxvaultSource
from xbookmark.search.service import SearchService


def test_tweetxvault_article_body_becomes_searchable_child_document(tmp_path: Path) -> None:
    export = tmp_path / "bookmarks.json"
    export.write_text(
        json.dumps(
            [
                {
                    "tweet_id": "900",
                    "text": "article attached",
                    "author": {"id": "9", "username": "writer", "display_name": "Writer"},
                    "article": {
                        "title": "Agent memory",
                        "summary_text": "A design note",
                        "content_text": (
                            "Checkpoint compaction preserves episodic recall across restarts."
                        ),
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    row = list(TweetxvaultSource(export_path=export).iter_bookmarks(None))[0]
    db.upsert_source_bookmark(row)

    results = SearchService(db).search("checkpoint compaction", limit=5)

    assert [result.tweet_id for result in results] == ["900"]
    assert results[0].matched_document_kind == "x_article"
    db.close()
