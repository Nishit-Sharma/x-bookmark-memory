from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xbookmark.index.embeddings import OptionalFeatureUnavailable, VisualEmbeddingProvider


@dataclass(frozen=True)
class VisualImageRecord:
    media_id: str
    parent_tweet_id: str
    path: Path
    source_hash: str
    processor_version: str


class LanceVisualIndex:
    TABLE_NAME = "visual_images"

    def __init__(self, index_dir: Path, embeddings: VisualEmbeddingProvider) -> None:
        self.index_dir = index_dir
        self.embeddings = embeddings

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

    def _matches(self, row: dict[str, Any] | None, image: VisualImageRecord) -> bool:
        return row is not None and (
            str(row.get("parent_tweet_id")) == image.parent_tweet_id
            and str(row.get("source_hash")) == image.source_hash
            and str(row.get("text_model_id")) == self.embeddings.text_model_id
            and str(row.get("image_model_id")) == self.embeddings.image_model_id
            and int(row.get("dimension", 0)) == self.embeddings.dimension
            and str(row.get("processor_version")) == image.processor_version
        )

    def rebuild(self, images: list[VisualImageRecord]) -> int:
        images = self._unique(images)
        db = self._connect()
        if not images:
            with suppress(Exception):
                db.drop_table(self.TABLE_NAME)
            return 0
        rows = self._rows(images)
        db.create_table(self.TABLE_NAME, data=rows, mode="overwrite")
        return len(rows)

    def is_available(self) -> bool:
        return self._open_table() is not None

    def indexed_media_ids(self) -> set[str]:
        table = self._open_table()
        if table is None:
            return set()
        return {str(row["media_id"]) for row in table.to_arrow().to_pylist()}
