from __future__ import annotations

from typing import Protocol

from xbookmark.db import ArchiveDB
from xbookmark.models import DocumentRecord


class DocumentIndex(Protocol):
    def index_documents(self, documents: list[DocumentRecord]) -> int: ...


class ReindexService:
    def __init__(self, db: ArchiveDB, index: DocumentIndex) -> None:
        self.db = db
        self.index = index

    def run(self) -> int:
        documents = list(self.db.iter_documents(dirty_only=True))
        if not documents:
            return 0
        indexed = self.index.index_documents(documents)
        if indexed != len(documents):
            raise RuntimeError("index did not acknowledge every dirty document")
        self.db.mark_documents_clean([document.document_id for document in documents])
        return indexed
