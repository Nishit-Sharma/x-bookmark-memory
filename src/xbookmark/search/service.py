from __future__ import annotations

from xbookmark.db import ArchiveDB
from xbookmark.index.fts import exact_search
from xbookmark.models import SearchResult
from xbookmark.search.filters import parse_query


class SearchService:
    def __init__(self, db: ArchiveDB) -> None:
        self.db = db

    def search(self, query: str, limit: int = 20) -> list[SearchResult]:
        return exact_search(self.db, parse_query(query), limit=limit)
