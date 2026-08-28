from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from xbookmark.index.embeddings import EmbeddingProvider, OptionalFeatureUnavailable
from xbookmark.models import DocumentRecord, IndexHit, SearchQuery


class HybridSearchBackend(ABC):
    @abstractmethod
    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        raise NotImplementedError


class HybridIndexBackend(HybridSearchBackend, ABC):
    @abstractmethod
    def index_documents(self, documents: list[DocumentRecord]) -> int:
        raise NotImplementedError


def reciprocal_rank_fusion(
    keyword: Sequence[IndexHit],
    dense: Sequence[IndexHit],
    *,
    k: int = 60,
) -> list[IndexHit]:
    combined: dict[str, dict[str, Any]] = {}
    for position, hit in enumerate(keyword, start=1):
        entry = combined.setdefault(
            hit.document_id,
            {
                "hit": hit,
                "keyword_rank": None,
                "dense_rank": None,
                "score": 0.0,
            },
        )
        rank = hit.keyword_rank or position
        entry["keyword_rank"] = rank
        entry["score"] += 1.0 / (k + rank)
    for position, hit in enumerate(dense, start=1):
        entry = combined.setdefault(
            hit.document_id,
            {
                "hit": hit,
                "keyword_rank": None,
                "dense_rank": None,
                "score": 0.0,
            },
        )
        rank = hit.dense_rank or position
        entry["dense_rank"] = rank
        entry["score"] += 1.0 / (k + rank)
        if not entry["hit"].text and hit.text:
            entry["hit"] = hit

    output: list[IndexHit] = []
    for entry in combined.values():
        source: IndexHit = entry["hit"]
        output.append(
            IndexHit(
                document_id=source.document_id,
                parent_tweet_id=source.parent_tweet_id,
                kind=source.kind,
                text=source.text,
                keyword_rank=entry["keyword_rank"],
                dense_rank=entry["dense_rank"],
                fused_score=float(entry["score"]),
            )
        )
    output.sort(key=lambda item: (-item.fused_score, item.document_id))
    return output


class LanceHybridIndex(HybridIndexBackend):
    TABLE_NAME = "documents"

    def __init__(self, index_dir: Path, embeddings: EmbeddingProvider) -> None:
        self.index_dir = index_dir
        self.embeddings = embeddings

    def _connect(self) -> Any:
        try:
            import lancedb
        except ImportError as exc:
            raise OptionalFeatureUnavailable("semantic search", extra="search") from exc
        self.index_dir.mkdir(parents=True, exist_ok=True)
        return lancedb.connect(str(self.index_dir))

    def _open_table(self) -> Any | None:
        db = self._connect()
        try:
            return db.open_table(self.TABLE_NAME)
        except Exception:
            return None

    def index_documents(self, documents: list[DocumentRecord]) -> int:
        if not documents:
            return 0
        vectors = self.embeddings.embed([document.text for document in documents])
        if len(vectors) != len(documents):
            raise RuntimeError("embedding count did not match document count")
        rows = [
            {
                "document_id": document.document_id,
                "parent_tweet_id": document.parent_tweet_id,
                "kind": document.kind,
                "text": document.text,
                "content_hash": document.content_hash,
                "model_id": self.embeddings.model_id,
                "vector": vector,
            }
            for document, vector in zip(documents, vectors, strict=True)
        ]
        db = self._connect()
        try:
            table = db.open_table(self.TABLE_NAME)
        except Exception:
            table = db.create_table(self.TABLE_NAME, data=rows)
        else:
            table.merge_insert(
                "document_id"
            ).when_matched_update_all().when_not_matched_insert_all().execute(rows)
        # Tiny tables and older LanceDB builds can search without a persistent FTS index.
        with suppress(Exception):
            table.create_fts_index("text", replace=True)
        return len(documents)

    def is_available(self) -> bool:
        return self._open_table() is not None

    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if not query.text.strip():
            return []
        table = self._open_table()
        if table is None:
            return []
        candidate_limit = max(limit * 4, 20)
        keyword: list[IndexHit] = []
        dense: list[IndexHit] = []
        try:
            keyword_rows = (
                table.search(query.text, query_type="fts", fts_columns="text")
                .limit(candidate_limit)
                .to_list()
            )
            keyword = [
                IndexHit(
                    document_id=str(row["document_id"]),
                    parent_tweet_id=str(row["parent_tweet_id"]),
                    kind=str(row.get("kind") or "tweet"),
                    text=str(row.get("text") or ""),
                    keyword_rank=index,
                )
                for index, row in enumerate(keyword_rows, start=1)
            ]
        except Exception:
            keyword = []

        query_vector = self.embeddings.query_embed(query.text)
        dense_rows = (
            table.search(query_vector, query_type="vector").limit(candidate_limit).to_list()
        )
        dense = [
            IndexHit(
                document_id=str(row["document_id"]),
                parent_tweet_id=str(row["parent_tweet_id"]),
                kind=str(row.get("kind") or "tweet"),
                text=str(row.get("text") or ""),
                dense_rank=index,
            )
            for index, row in enumerate(dense_rows, start=1)
        ]
        return reciprocal_rank_fusion(keyword, dense)[:limit]
