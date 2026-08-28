import builtins
from pathlib import Path

import pytest

from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.index.visual import LanceVisualIndex, VisualImageRecord


class FixtureVisualEmbeddings:
    text_model_id = "Qdrant/clip-ViT-B-32-text"
    image_model_id = "Qdrant/clip-ViT-B-32-vision"
    dimension = 512

    def __init__(self) -> None:
        self.batches: list[list[Path]] = []

    def embed_images(self, paths: list[Path]) -> list[list[float]]:
        self.batches.append(paths)
        return [[float(index)] * self.dimension for index, _path in enumerate(paths, start=1)]

    def query_embed(self, text: str) -> list[float]:
        return [float(len(text))] * self.dimension


def image(media_id: str, source_hash: str) -> VisualImageRecord:
    return VisualImageRecord(
        media_id=media_id,
        parent_tweet_id=f"tweet-{media_id}",
        path=Path(f"{media_id}.png"),
        source_hash=source_hash,
        processor_version="visual-v1",
    )


def test_visual_index_is_idempotent_and_rebuild_replaces_rows(tmp_path: Path) -> None:
    pytest.importorskip("lancedb")
    embeddings = FixtureVisualEmbeddings()
    index = LanceVisualIndex(tmp_path / "lancedb", embeddings)
    first = [image("m1", "a" * 64), image("m2", "b" * 64)]

    assert index.index_images(first) == 2
    assert index.index_images(first) == 0
    assert index.index_images([image("m1", "c" * 64)]) == 1
    assert embeddings.batches == [[Path("m1.png"), Path("m2.png")], [Path("m1.png")]]

    table = index._open_table()
    assert table is not None
    rows = {row["media_id"]: row for row in table.to_arrow().to_pylist()}
    assert set(rows) == {"m1", "m2"}
    assert index.indexed_media_ids() == {"m1", "m2"}
    assert rows["m1"]["source_hash"] == "c" * 64
    assert rows["m1"]["dimension"] == 512

    assert index.rebuild([image("m2", "b" * 64)]) == 1
    rebuilt = index._open_table()
    assert rebuilt is not None
    assert [row["media_id"] for row in rebuilt.to_arrow().to_pylist()] == ["m2"]


def test_visual_index_reports_missing_lancedb(tmp_path: Path, monkeypatch) -> None:
    original_import = builtins.__import__

    def missing_lancedb(name: str, *args, **kwargs):
        if name == "lancedb":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_lancedb)

    with pytest.raises(OptionalFeatureUnavailable, match="visual index"):
        LanceVisualIndex(tmp_path, FixtureVisualEmbeddings()).is_available()
