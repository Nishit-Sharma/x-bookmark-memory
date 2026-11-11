from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from xbookmark.index.embeddings import OptionalFeatureUnavailable, VisualEmbeddingProvider
from xbookmark.models import IndexHit, SearchQuery


class VisualSearchBackend(Protocol):
    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]: ...

    def related(self, parent_tweet_id: str, limit: int) -> list[IndexHit]: ...


@dataclass(frozen=True)
class VisualImageRecord:
    media_id: str
    parent_tweet_id: str
    path: Path
    source_hash: str
    processor_version: str


class LanceVisualIndex:
    TABLE_NAME = "visual_images"

    def __init__(
        self,
        index_dir: Path,
        embeddings: VisualEmbeddingProvider,
        *,
        current_media: Callable[[str | None, str | None, str | None], bool] | None = None,
    ) -> None:
        self.index_dir = index_dir
        self.embeddings = embeddings
        self.current_media = current_media

    def _connect(self) -> Any:
        try:
            import lancedb
        except ImportError as exc:
            raise OptionalFeatureUnavailable("visual index", extra="search") from exc
        self.index_dir.mkdir(parents=True, exist_ok=True)
        return lancedb.connect(str(self.index_dir))

    def _open_table(self) -> Any | None:
        db = self._connect()
        try:
            return db.open_table(self.TABLE_NAME)
        except Exception:
            return None

    def _unique(self, images: list[VisualImageRecord]) -> list[VisualImageRecord]:
        if len({image.media_id for image in images}) != len(images):
            raise ValueError("visual image batch contains duplicate media ids")
        return images

    def _rows(self, images: list[VisualImageRecord]) -> list[dict[str, Any]]:
        vectors = self.embeddings.embed_images([image.path for image in images])
        if len(vectors) != len(images):
            raise RuntimeError("visual embedding count did not match image count")
        if any(len(vector) != self.embeddings.dimension for vector in vectors):
            raise RuntimeError(
                f"visual embeddings must have {self.embeddings.dimension} dimensions"
            )
        return [
            {
                "media_id": image.media_id,
                "parent_tweet_id": image.parent_tweet_id,
                "source_hash": image.source_hash,
                "text_model_id": self.embeddings.text_model_id,
                "image_model_id": self.embeddings.image_model_id,
                "dimension": self.embeddings.dimension,
                "processor_version": image.processor_version,
                "vector": vector,
            }
            for image, vector in zip(images, vectors, strict=True)
        ]

    def index_images(self, images: list[VisualImageRecord]) -> int:
        images = self._unique(images)
        if not images:
            return 0
        table = self._open_table()
        # ponytail: scan metadata until archive scale warrants Lance scalar indices.
        existing = (
            {str(row["media_id"]): row for row in table.to_arrow().to_pylist()}
            if table is not None
            else {}
        )
        if any(not self._encoder_matches(row) for row in existing.values()):
            raise RuntimeError("visual model changed; explicit full visual rebuild required")
        pending = [
            image for image in images if not self._matches(existing.get(image.media_id), image)
        ]
        if not pending:
            return 0
        rows = self._rows(pending)
        if table is None:
            self._connect().create_table(self.TABLE_NAME, data=rows)
        else:
            table.merge_insert(
                "media_id"
            ).when_matched_update_all().when_not_matched_insert_all().execute(rows)
        return len(rows)

    def pending_images(
        self, images: list[VisualImageRecord], budget: int
    ) -> list[VisualImageRecord]:
        table = self._open_table()
        existing = (
            {str(row["media_id"]): row for row in table.to_arrow().to_pylist()}
            if table is not None
            else {}
        )
        return [
            image for image in images if not self._matches(existing.get(image.media_id), image)
        ][:budget]

    def matching_media_ids(self, images: list[VisualImageRecord]) -> set[str]:
        table = self._open_table()
        existing = (
            {str(row["media_id"]): row for row in table.to_arrow().to_pylist()}
            if table is not None
            else {}
        )
        return {
            image.media_id for image in images if self._matches(existing.get(image.media_id), image)
        }

    def _matches(self, row: dict[str, Any] | None, image: VisualImageRecord) -> bool:
        return row is not None and (
            str(row.get("parent_tweet_id")) == image.parent_tweet_id
            and str(row.get("source_hash")) == image.source_hash
            and self._encoder_matches(row)
            and str(row.get("processor_version")) == image.processor_version
        )

    def _encoder_matches(self, row: dict[str, Any]) -> bool:
        return (
            str(row.get("text_model_id")) == self.embeddings.text_model_id
            and str(row.get("image_model_id")) == self.embeddings.image_model_id
            and int(row.get("dimension", 0)) == self.embeddings.dimension
        )

    def rebuild(self, images: list[VisualImageRecord]) -> int:
        images = self._unique(images)
        db = self._connect()
        if not images:
            raise ValueError("empty visual rebuild refused; retained index is unchanged")
        rows = self._rows(images)
        db.create_table(self.TABLE_NAME, data=rows, mode="overwrite")
        return len(rows)

    def is_available(self) -> bool:
        return bool(self._current_rows())

    def indexed_media_ids(self) -> set[str]:
        return {str(row["media_id"]) for row in self._current_rows()}

    def _current_rows(self) -> list[dict[str, Any]]:
        table = self._open_table()
        if table is None:
            return []
        return [row for row in table.to_arrow().to_pylist() if self._encoder_matches(row)]

    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if not query.text.strip() or (table := self._open_table()) is None:
            return []
        vector = self.embeddings.query_embed(query.text)
        if len(vector) != self.embeddings.dimension:
            raise RuntimeError(
                f"visual query embeddings must have {self.embeddings.dimension} dimensions"
            )
        return self._search_vector(table, vector, limit)

    def related(self, parent_tweet_id: str, limit: int) -> list[IndexHit]:
        if (table := self._open_table()) is None:
            return []
        source = [
            row["vector"]
            for row in self._current_rows()
            if str(row["parent_tweet_id"]) == parent_tweet_id
            and self.current_media is not None
            and self.current_media(
                str(row["media_id"]), parent_tweet_id, str(row.get("source_hash") or "")
            )
        ]
        if not source:
            return []
        centroid = [sum(values) / len(source) for values in zip(*source, strict=True)]
        magnitude = sum(value * value for value in centroid) ** 0.5
        if magnitude:
            centroid = [value / magnitude for value in centroid]
        return self._search_vector(table, centroid, limit)

    def _search_vector(self, table: Any, vector: list[float], limit: int) -> list[IndexHit]:
        rows = table.search(vector, query_type="vector").limit(max(limit * 4, 20)).to_list()
        output: list[IndexHit] = []
        seen: set[str] = set()
        for row in rows:
            if not self._encoder_matches(row):
                continue
            parent_id = str(row["parent_tweet_id"])
            if self.current_media is not None and not self.current_media(
                str(row["media_id"]), parent_id, str(row.get("source_hash") or "") or None
            ):
                continue
            if parent_id in seen:
                continue
            seen.add(parent_id)
            output.append(
                IndexHit(
                    document_id=f"visual:{row['media_id']}",
                    content_hash=str(row.get("source_hash") or "") or None,
                    parent_tweet_id=parent_id,
                    kind="visual_image",
                    matched_modalities=("visual",),
                    matched_media_id=str(row["media_id"]),
                    visual_rank=len(output) + 1,
                )
            )
            if len(output) >= limit:
                break
        return output

    def image_vectors(self) -> list[dict[str, Any]]:
        return self._current_rows()
