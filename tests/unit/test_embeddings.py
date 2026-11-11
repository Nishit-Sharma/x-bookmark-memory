from __future__ import annotations

import builtins
import math
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from xbookmark.index.embeddings import (
    EmbeddingModelUnavailable,
    FastEmbedProvider,
    OptionalFeatureUnavailable,
    Siglip2VisualProvider,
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


def test_siglip2_provider_reports_missing_optional_dependency(monkeypatch) -> None:
    original_import = builtins.__import__

    def missing_transformers(name: str, *args, **kwargs):
        if name == "transformers":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_transformers)

    with pytest.raises(OptionalFeatureUnavailable, match="visual embeddings"):
        Siglip2VisualProvider().query_embed("hello")


class FakeTensor:
    def __init__(self, rows: list[list[float]]) -> None:
        self.rows = rows

    def norm(self, *, p: int, dim: int, keepdim: bool) -> FakeTensor:
        assert (p, dim, keepdim) == (2, -1, True)
        return FakeTensor([[math.sqrt(sum(value * value for value in row))] for row in self.rows])

    def clamp_min(self, minimum: float) -> FakeTensor:
        return FakeTensor([[max(row[0], minimum)] for row in self.rows])

    def div(self, lengths: FakeTensor) -> FakeTensor:
        return FakeTensor(
            [
                [value / length[0] for value in row]
                for row, length in zip(self.rows, lengths.rows, strict=True)
            ]
        )

    def detach(self) -> FakeTensor:
        return self

    def cpu(self) -> FakeTensor:
        return self

    def tolist(self) -> list[list[float]]:
        return self.rows


class FakeInputs(dict[str, Any]):
    def __init__(self, batch_size: int, devices: list[str]) -> None:
        super().__init__(batch_size=batch_size)
        self.devices = devices

    def to(self, device: str) -> FakeInputs:
        self.devices.append(device)
        return self


class FakeImage:
    def __enter__(self) -> FakeImage:
        return self

    def __exit__(self, *_args) -> None:
        pass

    def convert(self, mode: str) -> FakeImage:
        assert mode == "RGB"
        return FakeImage()

    def close(self) -> None:
        pass


class NoGrad:
    def __enter__(self) -> None:
        pass

    def __exit__(self, *_args) -> None:
        pass


def install_siglip_fakes(monkeypatch, *, mps: bool = True, fail_load: bool = False):
    devices: list[str] = []
    processor_calls: list[tuple[str, int, dict[str, Any]]] = []

    class Processor:
        def __call__(self, *, return_tensors: str, **values):
            assert return_tensors == "pt"
            kind = "images" if "images" in values else "text"
            batch = values[kind]
            options = {key: value for key, value in values.items() if key != kind}
            processor_calls.append((kind, len(batch), options))
            return FakeInputs(len(batch), devices)

    class Model:
        def __init__(self) -> None:
            self.moves: list[str] = []
            self.fail_mps_once = False

        def to(self, device: str) -> None:
            self.moves.append(device)

        def eval(self) -> None:
            pass

        def get_text_features(self, *, batch_size: int):
            if self.fail_mps_once and devices[-1] == "mps":
                self.fail_mps_once = False
                raise RuntimeError("mps failure")
            return FakeTensor([[1.0] * 768 for _ in range(batch_size)])

        def get_image_features(self, *, batch_size: int):
            return SimpleNamespace(
                pooler_output=FakeTensor([[2.0] * 768 for _ in range(batch_size)])
            )

    model = Model()

    class AutoProcessor:
        @staticmethod
        def from_pretrained(model_id: str):
            assert model_id == Siglip2VisualProvider.MODEL_ID
            return Processor()

    class AutoModel:
        @staticmethod
        def from_pretrained(model_id: str):
            assert model_id == Siglip2VisualProvider.MODEL_ID
            if fail_load:
                raise OSError(model_id)
            return model

    torch_module = ModuleType("torch")
    torch_module.backends = SimpleNamespace(  # type: ignore[attr-defined]
        mps=SimpleNamespace(is_available=lambda: mps)
    )
    torch_module.no_grad = NoGrad  # type: ignore[attr-defined]
    transformers_module = ModuleType("transformers")
    transformers_module.AutoProcessor = AutoProcessor  # type: ignore[attr-defined]
    transformers_module.AutoModel = AutoModel  # type: ignore[attr-defined]
    image_module = ModuleType("PIL.Image")
    image_module.open = lambda _path: FakeImage()  # type: ignore[attr-defined]
    pil_module = ModuleType("PIL")
    pil_module.Image = image_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch_module)
    monkeypatch.setitem(sys.modules, "transformers", transformers_module)
    monkeypatch.setitem(sys.modules, "PIL", pil_module)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)
    return model, devices, processor_calls


def test_siglip2_provider_shares_model_and_batches_images_on_mps(monkeypatch) -> None:
    model, devices, processor_calls = install_siglip_fakes(monkeypatch)
    provider = Siglip2VisualProvider()
    paths = [Path(f"image-{index}.png") for index in range(17)]

    text_vector = provider.query_embed("editorial layout")
    image_vectors = provider.embed_images(paths)

    assert len(text_vector) == 768
    assert len(image_vectors) == 17
    assert math.isclose(sum(value * value for value in text_vector), 1.0)
    assert processor_calls == [
        (
            "text",
            1,
            {"padding": "max_length", "max_length": 64, "truncation": True},
        ),
        ("images", 16, {}),
        ("images", 1, {}),
    ]
    assert model.moves == ["mps"]
    assert devices == ["mps", "mps", "mps"]
    assert provider.text_model_id == provider.image_model_id


def test_siglip2_provider_falls_back_to_cpu_after_mps_inference_failure(monkeypatch) -> None:
    model, devices, _calls = install_siglip_fakes(monkeypatch)
    model.fail_mps_once = True

    assert len(Siglip2VisualProvider().query_embed("layout")) == 768
    assert model.moves == ["mps", "cpu"]
    assert devices == ["mps", "cpu"]


def test_siglip2_provider_loads_processor_once_with_selected_model(monkeypatch) -> None:
    install_siglip_fakes(monkeypatch)
    processor_class = sys.modules["transformers"].AutoProcessor
    original_factory = processor_class.from_pretrained
    loaded_models: list[str] = []

    def load_processor(model_id: str):
        loaded_models.append(model_id)
        return original_factory(model_id)

    monkeypatch.setattr(processor_class, "from_pretrained", staticmethod(load_processor))
    provider = Siglip2VisualProvider()

    assert len(provider.query_embed("first layout")) == 768
    assert len(provider.query_embed("second layout")) == 768
    assert loaded_models == [Siglip2VisualProvider.MODEL_ID]


def test_siglip2_provider_reports_unavailable_model_weights(monkeypatch) -> None:
    install_siglip_fakes(monkeypatch, fail_load=True)

    with pytest.raises(EmbeddingModelUnavailable, match="visual encoder is unavailable"):
        Siglip2VisualProvider().embed_images([Path("image.png")])
