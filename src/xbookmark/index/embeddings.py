from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol


class OptionalFeatureUnavailable(RuntimeError):
    def __init__(self, feature: str, *, extra: str) -> None:
        super().__init__(f"{feature} is unavailable; install x-bookmark-memory[{extra}]")
        self.feature = feature
        self.extra = extra


class EmbeddingModelUnavailable(RuntimeError):
    pass


class EmbeddingProvider(Protocol):
    @property
    def model_id(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

    def query_embed(self, text: str) -> list[float]: ...


class VisualEmbeddingProvider(Protocol):
    @property
    def text_model_id(self) -> str: ...

    @property
    def image_model_id(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_images(self, paths: Sequence[Path]) -> list[list[float]]: ...

    def query_embed(self, text: str) -> list[float]: ...


class FastEmbedProvider:
    def __init__(self, model_id: str) -> None:
        self._model_id = model_id
        self._model: object | None = None

    @property
    def model_id(self) -> str:
        return self._model_id

    def _load(self) -> object:
        if self._model is not None:
            return self._model
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise OptionalFeatureUnavailable("semantic search", extra="search") from exc
        self._model = TextEmbedding(model_name=self._model_id)
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        model = self._load()
        values = model.embed(list(texts))  # type: ignore[attr-defined]
        return [list(map(float, vector)) for vector in values]

    def query_embed(self, text: str) -> list[float]:
        model = self._load()
        values = model.query_embed(text)  # type: ignore[attr-defined]
        try:
            vector = next(iter(values))
        except StopIteration as exc:
            raise RuntimeError("embedding provider returned no query vector") from exc
        return list(map(float, vector))


class FastEmbedVisualProvider:
    TEXT_MODEL_ID = "Qdrant/clip-ViT-B-32-text"
    IMAGE_MODEL_ID = "Qdrant/clip-ViT-B-32-vision"
    DIMENSION = 512

    def __init__(self) -> None:
        self._text_model: object | None = None
        self._image_model: object | None = None

    @property
    def text_model_id(self) -> str:
        return self.TEXT_MODEL_ID

    @property
    def image_model_id(self) -> str:
        return self.IMAGE_MODEL_ID

    @property
    def dimension(self) -> int:
        return self.DIMENSION

    def _load_text(self) -> object:
        if self._text_model is not None:
            return self._text_model
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise OptionalFeatureUnavailable("visual embeddings", extra="search") from exc
        try:
            self._text_model = TextEmbedding(model_name=self.text_model_id)
        except Exception as exc:
            raise EmbeddingModelUnavailable(
                f"visual text encoder is unavailable: {self.text_model_id}"
            ) from exc
        return self._text_model

    def _load_image(self) -> object:
        if self._image_model is not None:
            return self._image_model
        try:
            from fastembed import ImageEmbedding
        except ImportError as exc:
            raise OptionalFeatureUnavailable("visual embeddings", extra="search") from exc
        try:
            self._image_model = ImageEmbedding(model_name=self.image_model_id)
        except Exception as exc:
            raise EmbeddingModelUnavailable(
                f"visual image encoder is unavailable: {self.image_model_id}"
            ) from exc
        return self._image_model

    def embed_images(self, paths: Sequence[Path]) -> list[list[float]]:
        model = self._load_image()
        try:
            values = model.embed(list(paths))  # type: ignore[attr-defined]
            return [list(map(float, vector)) for vector in values]
        except Exception as exc:
            raise EmbeddingModelUnavailable(
                f"visual image encoder failed: {self.image_model_id}"
            ) from exc

    def query_embed(self, text: str) -> list[float]:
        model = self._load_text()
        try:
            values = model.query_embed(text)  # type: ignore[attr-defined]
            vector = next(iter(values))
        except Exception as exc:
            raise EmbeddingModelUnavailable(
                f"visual text encoder failed: {self.text_model_id}"
            ) from exc
        return list(map(float, vector))
