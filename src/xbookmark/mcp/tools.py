from __future__ import annotations

from typing import Any

from xbookmark.db import ArchiveDB
from xbookmark.index.hybrid import HybridSearchBackend
from xbookmark.search.service import SearchService


class BookmarkTools:
    def __init__(self, db: ArchiveDB, hybrid_index: HybridSearchBackend | None = None) -> None:
        self.db = db
        self.search = SearchService(db, hybrid_index=hybrid_index)

    def search_bookmarks(
        self, query: str, limit: int = 20, include_children: bool = True
    ) -> list[dict[str, Any]]:
        return [
            result.model_dump(mode="json")
            for result in self.search.search(
                query, limit=limit, include_children=include_children
            )
        ]

    def get_bookmark(self, tweet_id: str) -> dict[str, Any]:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(f"bookmark not found: {tweet_id}")
        detail["thread_context"] = self.db.get_thread(tweet_id)
        return detail

    def get_thread(self, tweet_id: str) -> list[dict[str, Any]]:
        return self.db.get_thread(tweet_id)

    def search_authors(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.db.search_authors(query, limit=limit)

    def search_linked_content(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.db.search_linked_content(query, limit=limit)

    def get_media_text(self, media_id: str) -> dict[str, Any]:
        media = self.db.get_media_text(media_id)
        if media is None:
            raise KeyError(f"media not found: {media_id}")
        return media

    def find_related(self, tweet_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return [
            result.model_dump(mode="json") for result in self.search.related(tweet_id, limit=limit)
        ]
