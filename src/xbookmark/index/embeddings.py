from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class OptionalFeatureUnavailable(RuntimeError):
    def __init__(self, feature: str, *, extra: str) -> None:
        super().__init__(f"{feature} is unavailable; install x-bookmark-memory[{extra}]")
        self.feature = feature
        self.extra = extra


class EmbeddingProvider(Protocol):
    @property
    def model_id(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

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
