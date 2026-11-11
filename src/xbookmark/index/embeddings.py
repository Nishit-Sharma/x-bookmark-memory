from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol, cast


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


class Siglip2VisualProvider:
    MODEL_ID = "google/siglip2-base-patch16-224"
    DIMENSION = 768
    IMAGE_BATCH_SIZE = 16

    def __init__(self) -> None:
        self._model: Any | None = None
        self._processor: Any | None = None
        self._torch: Any | None = None
        self._image: Any | None = None
        self._device = "cpu"

    @property
    def text_model_id(self) -> str:
        return self.MODEL_ID

    @property
    def image_model_id(self) -> str:
        return self.MODEL_ID

    @property
    def dimension(self) -> int:
        return self.DIMENSION

    def _load(self) -> tuple[Any, Any, Any, Any]:
        if self._model is not None:
            return self._model, self._processor, self._torch, self._image
        try:
            import torch
            from PIL import Image
            from transformers import AutoModel, AutoProcessor
        except ImportError as exc:
            raise OptionalFeatureUnavailable("visual embeddings", extra="search") from exc
        try:
            # Transformers leaves this factory untyped; constrain the call at the boundary.
            load_processor = cast(Callable[[str], Any], AutoProcessor.from_pretrained)
            processor = load_processor(self.MODEL_ID)
            model = AutoModel.from_pretrained(self.MODEL_ID)
            mps = getattr(torch.backends, "mps", None)
            device = "mps" if mps is not None and mps.is_available() else "cpu"
            try:
                model.to(device)
            except Exception:
                if device != "mps":
                    raise
                device = "cpu"
                model.to(device)
            model.eval()
        except Exception as exc:
            raise EmbeddingModelUnavailable(
                f"visual encoder is unavailable: {self.MODEL_ID}"
            ) from exc
        self._model = model
        self._processor = processor
        self._torch = torch
        self._image = Image
        self._device = device
        return model, processor, torch, Image

    def _encode(self, method: str, inputs: Any) -> list[list[float]]:
        model, _processor, torch, _image = self._load()

        def run(device: str) -> Any:
            with torch.no_grad():
                return getattr(model, method)(**inputs.to(device))

        try:
            try:
                features = run(self._device)
            except Exception:
                if self._device != "mps":
                    raise
                self._device = "cpu"
                model.to(self._device)
                features = run(self._device)
            features = getattr(features, "pooler_output", features)
            lengths = features.norm(p=2, dim=-1, keepdim=True).clamp_min(1e-12)
            return cast(list[list[float]], features.div(lengths).detach().cpu().tolist())
        except Exception as exc:
            raise EmbeddingModelUnavailable(f"visual encoder failed: {self.MODEL_ID}") from exc

    def embed_images(self, paths: Sequence[Path]) -> list[list[float]]:
        if not paths:
            return []
        _model, processor, _torch, image_module = self._load()
        vectors: list[list[float]] = []
        for start in range(0, len(paths), self.IMAGE_BATCH_SIZE):
            images: list[Any] = []
            try:
                for path in paths[start : start + self.IMAGE_BATCH_SIZE]:
                    with image_module.open(path) as image:
                        images.append(image.convert("RGB"))
                inputs = processor(images=images, return_tensors="pt")
            finally:
                for image in images:
                    image.close()
            vectors.extend(self._encode("get_image_features", inputs))
        return vectors

    def query_embed(self, text: str) -> list[float]:
        _model, processor, _torch, _image = self._load()
        vectors = self._encode(
            "get_text_features",
            processor(
                text=[text],
                padding="max_length",
                max_length=64,
                truncation=True,
                return_tensors="pt",
            ),
        )
        if not vectors:
            raise EmbeddingModelUnavailable(f"visual encoder returned no vector: {self.MODEL_ID}")
        return vectors[0]
