from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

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
                content_hash=source.content_hash,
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


def parent_reciprocal_rank_fusion(
    text: Sequence[IndexHit],
    visual: Sequence[IndexHit],
    *,
    visual_weight: float = 1.0,
    k: int = 60,
) -> list[IndexHit]:
    """Fuse the best text and image ranks once per parent bookmark."""
    combined: dict[str, dict[str, Any]] = {}
    for position, hit in enumerate(text, start=1):
        parent_id = hit.parent_tweet_id
        if not parent_id:
            continue
        if parent_id in combined:
            old = combined[parent_id]["text"]
            keyword = min(
                [v for v in (old.keyword_rank, hit.keyword_rank) if v is not None], default=None
            )
            dense = min(
                [v for v in (old.dense_rank, hit.dense_rank) if v is not None], default=None
            )
            combined[parent_id]["text"] = old.model_copy(
                update={"keyword_rank": keyword, "dense_rank": dense}
            )
            combined[parent_id]["support"] = sum(
                1.0 / (k + rank) for rank in (keyword, dense) if rank is not None
            )
            continue
        rank = hit.text_rank or position
        combined[parent_id] = {
            "text": hit,
            "visual": None,
            "text_rank": rank,
            "visual_rank": None,
            "score": 0.0,
            "support": sum(
                1.0 / (k + r) for r in (hit.keyword_rank, hit.dense_rank) if r is not None
            )
            or 1.0 / (k + rank),
        }
    for rank, entry in enumerate(sorted(combined.values(), key=lambda item: -item["support"]), 1):
        entry["text_rank"] = rank
        entry["score"] = 1.0 / (k + rank)
    seen_visual: set[str] = set()
    for position, hit in enumerate(visual, start=1):
        parent_id = hit.parent_tweet_id
        if not parent_id or parent_id in seen_visual:
            continue
        seen_visual.add(parent_id)
        rank = hit.visual_rank or position
        entry = combined.setdefault(
            parent_id,
            {
                "text": None,
                "visual": None,
                "text_rank": None,
                "visual_rank": None,
                "score": 0.0,
            },
        )
        entry["visual"] = hit
        entry["visual_rank"] = rank
        entry["score"] += visual_weight / (k + rank)

    output: list[IndexHit] = []
    for parent_id, entry in combined.items():
        text_hit: IndexHit | None = entry["text"]
        visual_hit: IndexHit | None = entry["visual"]
        source = text_hit or visual_hit
        assert source is not None
        modalities: tuple[Literal["text", "visual"], ...] = (
            ("text", "visual") if text_hit and visual_hit else source.matched_modalities
        )
        output.append(
            IndexHit(
                document_id=source.document_id,
                content_hash=source.content_hash,
                parent_tweet_id=parent_id,
                kind=text_hit.kind if text_hit else "visual_image",
                text=text_hit.text if text_hit else "",
                matched_modalities=modalities,
                matched_media_id=visual_hit.matched_media_id if visual_hit else None,
                text_rank=entry["text_rank"],
                visual_rank=entry["visual_rank"],
                keyword_rank=text_hit.keyword_rank if text_hit else None,
                dense_rank=text_hit.dense_rank if text_hit else None,
                fused_score=float(entry["score"]),
            )
        )
    output.sort(key=lambda item: (-item.fused_score, item.parent_tweet_id or ""))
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
        table = self._open_table()
        if table is not None:
            models = table.to_arrow().select(["model_id"]).to_pylist()
            if any(row["model_id"] != self.embeddings.model_id for row in models):
                raise RuntimeError("text model changed; explicit reindex --full required")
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

    def rebuild(self, documents: list[DocumentRecord]) -> int:
        if not documents:
            raise ValueError("empty full rebuild is refused; retained index is unchanged")
        vectors = self.embeddings.embed([d.text for d in documents])
        if len(vectors) != len(documents):
            raise RuntimeError("embedding count did not match document count")
        rows = [
            {
                "document_id": d.document_id,
                "parent_tweet_id": d.parent_tweet_id,
                "kind": d.kind,
                "text": d.text,
                "content_hash": d.content_hash,
                "model_id": self.embeddings.model_id,
                "vector": v,
            }
            for d, v in zip(documents, vectors, strict=True)
        ]
        self._connect().create_table(self.TABLE_NAME, data=rows, mode="overwrite")
        return len(rows)

    def is_available(self) -> bool:
        return self._open_table() is not None

    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if not query.text.strip():
            return []
        table = self._open_table()
        if table is None:
            return []
        model_rows = table.to_arrow().select(["model_id"]).to_pylist()
        if any(row["model_id"] != self.embeddings.model_id for row in model_rows):
            raise RuntimeError("text model changed; explicit reindex --full required")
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
                    content_hash=str(row.get("content_hash") or "") or None,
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
                content_hash=str(row.get("content_hash") or "") or None,
                parent_tweet_id=str(row["parent_tweet_id"]),
                kind=str(row.get("kind") or "tweet"),
                text=str(row.get("text") or ""),
                dense_rank=index,
            )
            for index, row in enumerate(dense_rows, start=1)
        ]
        return reciprocal_rank_fusion(keyword, dense)[:limit]
