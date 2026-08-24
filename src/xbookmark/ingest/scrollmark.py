from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from xbookmark.ingest.xarchive import normalize_xarchive_record
from xbookmark.models import SourceBookmark, SourceCursor


class ScrollmarkSource:
    name = "scrollmark"

    def __init__(self, path: Path) -> None:
        self.path = path

    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]:
        del cursor
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            for key in ("bookmarks", "tweets", "items", "data"):
                value = payload.get(key)
                if isinstance(value, list):
                    payload = value
                    break
        if not isinstance(payload, list):
            raise ValueError("Scrollmark export must contain a list of bookmarks")
        for item in payload:
            if not isinstance(item, dict):
                continue
            bookmark = normalize_xarchive_record(item)
            yield bookmark.model_copy(update={"source_adapter": self.name})

    def checkpoint(self) -> SourceCursor | None:
        return None
