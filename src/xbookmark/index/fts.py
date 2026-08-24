from __future__ import annotations

from xbookmark.db import ArchiveDB
from xbookmark.models import SearchQuery, SearchResult


def exact_search(db: ArchiveDB, query: SearchQuery, limit: int = 20) -> list[SearchResult]:
    return db.search(query, limit=limit)
