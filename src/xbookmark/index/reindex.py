from __future__ import annotations

from itertools import islice
from typing import Protocol

from xbookmark.db import ArchiveDB
from xbookmark.models import DocumentRecord


class DocumentIndex(Protocol):
    def index_documents(self, documents: list[DocumentRecord]) -> int: ...


class ReindexService:
    def __init__(self, db: ArchiveDB, index: DocumentIndex) -> None:
        self.db = db
        self.index = index

    def run(self, *, batch_size: int = 256) -> int:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        total = 0
        while documents := list(islice(self.db.iter_documents(dirty_only=True), batch_size)):
            indexed = self.index.index_documents(documents)
            if indexed != len(documents):
                raise RuntimeError("index did not acknowledge every dirty document")
            self.db.mark_documents_clean([document.document_id for document in documents])
            total += indexed
        return total
