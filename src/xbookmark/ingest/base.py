from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from xbookmark.models import SourceBookmark, SourceCursor


class BookmarkSource(Protocol):
    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]: ...

    def checkpoint(self) -> SourceCursor | None: ...
