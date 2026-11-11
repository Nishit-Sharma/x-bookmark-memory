import builtins
from pathlib import Path

import pytest

from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.index.visual import LanceVisualIndex, VisualImageRecord
from xbookmark.models import SearchQuery


class FixtureVisualEmbeddings:
    text_model_id = "google/siglip2-base-patch16-224"
    image_model_id = "google/siglip2-base-patch16-224"
    dimension = 768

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
    index = LanceVisualIndex(
        tmp_path / "lancedb", embeddings, current_media=lambda media, parent, digest: True
    )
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
    assert rows["m1"]["dimension"] == 768

    assert index.rebuild([image("m2", "b" * 64)]) == 1
    rebuilt = index._open_table()
    assert rebuilt is not None
    assert [row["media_id"] for row in rebuilt.to_arrow().to_pylist()] == ["m2"]


def test_visual_index_rebuilds_when_encoder_changes(tmp_path: Path) -> None:
    pytest.importorskip("lancedb")
    old_index = LanceVisualIndex(tmp_path / "lancedb", FixtureVisualEmbeddings())
    records = [image("m1", "a" * 64), image("m2", "b" * 64)]
    assert old_index.index_images(records) == 2

    class ReplacementEmbeddings(FixtureVisualEmbeddings):
        text_model_id = "replacement"
        image_model_id = "replacement"
        dimension = 512

    replacement = LanceVisualIndex(tmp_path / "lancedb", ReplacementEmbeddings())

    with pytest.raises(RuntimeError, match="explicit full visual rebuild"):
        replacement.index_images(records)
    assert replacement.rebuild(records) == 2
    assert replacement.indexed_media_ids() == {"m1", "m2"}
    assert old_index.indexed_media_ids() == set()
    rows = replacement.image_vectors()
    assert {row["text_model_id"] for row in rows} == {"replacement"}
    assert {row["dimension"] for row in rows} == {512}


def test_visual_index_reports_missing_lancedb(tmp_path: Path, monkeypatch) -> None:
    original_import = builtins.__import__

    def missing_lancedb(name: str, *args, **kwargs):
        if name == "lancedb":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_lancedb)

    with pytest.raises(OptionalFeatureUnavailable, match="visual index"):
        LanceVisualIndex(tmp_path, FixtureVisualEmbeddings()).is_available()


class FakeQuery:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def limit(self, _limit: int):
        return self

    def to_list(self) -> list[dict[str, object]]:
        return self.rows


class FakeTable:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def search(self, _vector, *, query_type: str):
        assert query_type == "vector"
        return FakeQuery(self.rows)


def test_visual_search_keeps_the_best_image_per_parent(tmp_path: Path, monkeypatch) -> None:
    index = LanceVisualIndex(tmp_path, FixtureVisualEmbeddings())
    encoder = {
        "text_model_id": FixtureVisualEmbeddings.text_model_id,
        "image_model_id": FixtureVisualEmbeddings.image_model_id,
        "dimension": FixtureVisualEmbeddings.dimension,
    }
    table = FakeTable(
        [
            {"media_id": "m2", "parent_tweet_id": "tweet-a", **encoder},
            {"media_id": "m1", "parent_tweet_id": "tweet-a", **encoder},
            {"media_id": "m3", "parent_tweet_id": "tweet-b", **encoder},
        ]
    )
    monkeypatch.setattr(index, "_open_table", lambda: table)

    hits = index.search(SearchQuery(text="dashboard layout"), limit=5)

    assert [hit.parent_tweet_id for hit in hits] == ["tweet-a", "tweet-b"]
    assert [hit.matched_media_id for hit in hits] == ["m2", "m3"]
