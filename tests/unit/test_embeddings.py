import builtins
import sys
from pathlib import Path
from types import ModuleType

import pytest

from xbookmark.index.embeddings import (
    EmbeddingModelUnavailable,
    FastEmbedProvider,
    FastEmbedVisualProvider,
    OptionalFeatureUnavailable,
)


def test_fastembed_provider_reports_missing_optional_dependency(monkeypatch) -> None:
    original_import = builtins.__import__

    def missing_fastembed(name: str, *args, **kwargs):
        if name == "fastembed":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_fastembed)
    provider = FastEmbedProvider("BAAI/bge-small-en-v1.5")

    with pytest.raises(OptionalFeatureUnavailable, match="semantic search"):
        provider.embed(["hello"])
    with pytest.raises(OptionalFeatureUnavailable, match="visual embeddings"):
        FastEmbedVisualProvider().query_embed("hello")


def test_visual_provider_uses_paired_clip_models(monkeypatch) -> None:
    loaded: list[str] = []

    class TextEmbedding:
        def __init__(self, *, model_name: str) -> None:
            loaded.append(model_name)

        def query_embed(self, text: str):
            assert text == "editorial layout"
            return [[0.25] * 512]

    class ImageEmbedding:
        def __init__(self, *, model_name: str) -> None:
            loaded.append(model_name)

        def embed(self, paths: list[Path]):
            assert paths == [Path("image.png")]
            return [[0.5] * 512]

    module = ModuleType("fastembed")
    module.TextEmbedding = TextEmbedding  # type: ignore[attr-defined]
    module.ImageEmbedding = ImageEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", module)
    provider = FastEmbedVisualProvider()

    assert len(provider.query_embed("editorial layout")) == 512
    assert len(provider.embed_images([Path("image.png")])[0]) == 512
    assert loaded == [provider.text_model_id, provider.image_model_id]


def test_visual_provider_reports_unavailable_model_weights(monkeypatch) -> None:
    class ImageEmbedding:
        def __init__(self, *, model_name: str) -> None:
            raise OSError(model_name)

    module = ModuleType("fastembed")
    module.ImageEmbedding = ImageEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", module)

    with pytest.raises(EmbeddingModelUnavailable, match="visual image encoder is unavailable"):
        FastEmbedVisualProvider().embed_images([Path("image.png")])
