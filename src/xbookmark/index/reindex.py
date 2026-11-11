from __future__ import annotations

from itertools import islice
from typing import Protocol

from xbookmark.db import ArchiveDB
from xbookmark.models import DocumentRecord


class DocumentIndex(Protocol):
    def index_documents(self, documents: list[DocumentRecord]) -> int: ...


def text_chunks(documents: list[DocumentRecord]) -> list[DocumentRecord]:
    output = []
    for doc in documents:
        if len(doc.text) <= 1800:
            output.append(doc)
        else:
            for start in range(0, len(doc.text), 1600):
                output.append(
                    doc.model_copy(
                        update={
                            "document_id": f"{doc.document_id}#chunk:{start}",
                            "text": doc.text[start : start + 1800],
                        }
                    )
                )
    return output


class ReindexService:
    def __init__(self, db: ArchiveDB, index: DocumentIndex) -> None:
        self.db = db
        self.index = index

    def run(self, *, batch_size: int = 256, max_documents: int = 100, full: bool = False) -> int:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        if max_documents < 0:
            raise ValueError("max_documents must be nonnegative")
        if full:
            documents = list(islice(self.db.iter_documents(), max_documents + 1))
            if len(documents) > max_documents:
                raise ValueError("full rebuild exceeds explicit document budget; increase --budget")
            rebuild = getattr(self.index, "rebuild", None)
            if rebuild is None:
                raise ValueError("index does not support atomic full rebuild")
            if (
                sum(
                    max(1, (len(d.text) + 1599) // 1600) if len(d.text) > 1800 else 1
                    for d in documents
                )
                > max_documents
            ):
                raise ValueError("full rebuild exceeds vector budget; increase --budget")
            chunks = text_chunks(documents)
            indexed = rebuild(chunks)
            if indexed != len(chunks):
                raise RuntimeError("index did not acknowledge full rebuild")
            self.db.mark_documents_clean(
                [d.document_id for d in documents],
                expected_hashes={d.document_id: d.content_hash for d in documents},
            )
            return len(documents)
        total = 0
        vectors_used = 0
        while total < max_documents and (
            documents := list(
                islice(
                    self.db.iter_documents(dirty_only=True), min(batch_size, max_documents - total)
                )
            )
        ):
            bounded = []
            for doc in documents:
                count = max(1, (len(doc.text) + 1599) // 1600) if len(doc.text) > 1800 else 1
                if vectors_used + count > max_documents:
                    break
                bounded.append(doc)
                vectors_used += count
            documents = bounded
            if not documents:
                break
            chunks = text_chunks(documents)
            indexed = self.index.index_documents(chunks)
            if indexed != len(chunks):
                raise RuntimeError("index did not acknowledge every dirty document")
            self.db.mark_documents_clean(
                [document.document_id for document in documents],
                expected_hashes={d.document_id: d.content_hash for d in documents},
            )
            total += len(documents)
        return total
