from pathlib import Path
from types import SimpleNamespace

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.index.hybrid import HybridSearchBackend
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.models import IndexHit, SearchQuery, SourceMedia
from xbookmark.search.service import SearchService


class SemanticFixtureIndex(HybridSearchBackend):
    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if "long term context" in query.text.lower():
            return [
                IndexHit(
                    document_id="tweet:1001",
                    parent_tweet_id="1001",
                    kind="tweet",
                    text=(
                        "Persistent memory for coding agents works better when the retrieval "
                        "layer keeps provenance."
                    ),
                    dense_rank=1,
                    fused_score=0.9,
                )
            ][:limit]
        return []


class VisualFixtureIndex:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if self.fail:
            raise RuntimeError("visual coverage is incomplete")
        return [
            IndexHit(
                document_id="visual:m1",
                parent_tweet_id="1001",
                kind="visual_image",
                matched_modalities=("visual",),
                matched_media_id="m1",
                content_hash="fixturehash",
                visual_rank=1,
            ),
            IndexHit(
                document_id="visual:m2",
                parent_tweet_id="1002",
                kind="visual_image",
                matched_modalities=("visual",),
                matched_media_id="m2",
                content_hash="fixturehash",
                visual_rank=2,
            ),
        ][:limit]

    def related(self, parent_tweet_id: str, limit: int) -> list[IndexHit]:
        return self.search(SearchQuery(text=parent_tweet_id), limit)


def test_search_service_hydrates_semantic_result_without_exact_keywords(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    results = SearchService(db, hybrid_index=SemanticFixtureIndex()).search(
        "long term context for autonomous software", limit=5
    )

    assert results[0].tweet_id == "1001"
    assert results[0].dense_rank == 1
    assert results[0].matched_document_kind == "tweet"


def test_search_fuses_modalities_once_per_parent_with_media_evidence(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    seed_visual(db, fixture_dir)
    results = SearchService(
        db,
        hybrid_index=SemanticFixtureIndex(),
        visual_index=VisualFixtureIndex(),
    ).search("long term context for autonomous software", limit=5)

    assert [result.tweet_id for result in results] == ["1001", "1002"]
    assert results[0].matched_modalities == ("text", "visual")
    assert results[0].matched_media_id == "m1"
    assert results[1].matched_modalities == ("visual",)
    assert results[1].matched_media_id == "m2"


def test_visual_failure_keeps_text_results(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    seed_visual(db, fixture_dir)
    results = SearchService(
        db,
        hybrid_index=SemanticFixtureIndex(),
        visual_index=VisualFixtureIndex(fail=True),
    ).search("long term context for autonomous software", limit=5)

    assert [result.tweet_id for result in results] == ["1001"]
    assert results[0].matched_modalities == ("text",)


def test_visual_results_keep_bookmark_metadata_filters(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    seed_visual(db, fixture_dir)
    results = SearchService(db, visual_index=VisualFixtureIndex()).search(
        "interface from:bob has:media folder:Research", limit=5
    )

    assert [result.tweet_id for result in results] == ["1002"]


class RelatedFixtureIndex(HybridSearchBackend):
    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        return [
            IndexHit(
                document_id="tweet:1001",
                parent_tweet_id="1001",
                kind="tweet",
                text="source",
                dense_rank=1,
                fused_score=0.9,
            ),
            IndexHit(
                document_id="tweet:1003",
                parent_tweet_id="1003",
                kind="tweet",
                text="SQLite local knowledge tools",
                dense_rank=2,
                fused_score=0.8,
            ),
        ][:limit]


def test_related_excludes_source_tweet(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    results = SearchService(db, hybrid_index=RelatedFixtureIndex()).related("1001", limit=5)

    assert [result.tweet_id for result in results] == ["1003"]


def test_related_fuses_text_and_visual_without_duplicate_parents(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    seed_visual(db, fixture_dir)
    results = SearchService(
        db,
        hybrid_index=RelatedFixtureIndex(),
        visual_index=VisualFixtureIndex(),
    ).related("1001", limit=5)

    assert [result.tweet_id for result in results] == ["1002", "1003"]
    assert results[0].matched_modalities == ("visual",)
    assert results[0].matched_media_id == "m2"


class MixedKindFixtureIndex(HybridSearchBackend):
    def search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        return [
            IndexHit(
                document_id="linked_page:1",
                parent_tweet_id="1003",
                kind="linked_page",
                text="memory in a linked page",
                keyword_rank=1,
                fused_score=0.8,
            ),
            IndexHit(
                document_id="tweet:1001",
                parent_tweet_id="1001",
                kind="tweet",
                text="memory in tweet",
                keyword_rank=2,
                fused_score=0.7,
            ),
        ][:limit]


def test_hybrid_kind_filter_applies_to_document_hits(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    db.upsert_document(
        "linked_page:1", "1003", "linked_page", "memory in a linked page", {}, "fixturehash"
    )
    results = SearchService(db, hybrid_index=MixedKindFixtureIndex()).search(
        "memory kind:linked_page", limit=5
    )

    assert [result.tweet_id for result in results] == ["1003"]
    assert results[0].matched_document_kind == "linked_page"


def test_hybrid_search_never_exceeds_limit(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)

    results = SearchService(db, hybrid_index=RelatedFixtureIndex()).search("memory", limit=1)

    assert len(results) == 1


def test_related_distinguishes_missing_bookmark_and_missing_index(
    tmp_path: Path, fixture_dir: Path
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    service = SearchService(db)

    with pytest.raises(KeyError):
        service.related("missing")
    with pytest.raises(OptionalFeatureUnavailable):
        service.related("1001")


def test_hybrid_filters_do_not_scan_the_whole_archive(
    tmp_path: Path, fixture_dir: Path, monkeypatch
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    limits: list[int] = []
    original = db.search

    def recording_search(query: SearchQuery, limit: int = 20):
        limits.append(limit)
        return original(query, limit)

    monkeypatch.setattr(db, "search", recording_search)

    SearchService(db, hybrid_index=SemanticFixtureIndex()).search(
        "long term context from:alice", limit=5
    )

    assert limits == [5]


def seed_visual(db, fixture_dir):
    for post in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        if post.tweet_id not in {"1001", "1002"}:
            continue
        media_id = "m1" if post.tweet_id == "1001" else "m2"
        media = SourceMedia(
            media_id=media_id, media_type="photo", source_url="https://example.com/" + media_id
        )
        db.upsert_source_bookmark(
            post.model_copy(update={"media": (media,), "raw_payload": {"visual_fixture": media_id}})
        )
        db.store_media_asset(
            media_id, SimpleNamespace(relative_path="fixture.png", sha256="fixturehash")
        )


def test_trailing_dot_domain_is_consistent_with_semantic_backend(tmp_path: Path):
    from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="1",
            canonical_url="https://x.com/u/status/1",
            text="needle",
            author=SourceAuthor(author_id="u", username="u", display_name="U"),
            raw_payload={},
            links=(SourceLink(url="https://github.com./a"),),
        )
    )

    class Index:
        def search(self, query, limit):
            return [IndexHit(document_id="tweet:1", parent_tweet_id="1", dense_rank=1)]

    assert [r.tweet_id for r in SearchService(db).search("needle domain:github.com")] == ["1"]
    assert [
        r.tweet_id
        for r in SearchService(db, hybrid_index=Index()).search("needle domain:github.com")
    ] == ["1"]
