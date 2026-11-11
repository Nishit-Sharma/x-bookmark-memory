"""Offline acceptance for the 2026-10-22 research evidence contract."""

from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.enrich.links import LinkExtractor
from xbookmark.ingest.tweetxvault import normalize_tweetxvault_record
from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink
from xbookmark.search.service import SearchService


def post(i: int, **changes):
    values = dict(
        tweet_id=str(i),
        canonical_url=f"https://x.com/u/status/{i}",
        text="caption",
        author=SourceAuthor(author_id="u", username="u", display_name="U"),
        source_adapter="fixture",
        raw_payload={"id": str(i)},
    )
    values.update(changes)
    return SourceBookmark(**values)


def test_full_note_and_exact_raw_are_preserved():
    raw = {
        "id": "1",
        "text": "short",
        "note_tweet_text": "full late needle",
        "raw_json": {"views": {"count": 9}},
    }
    result = normalize_tweetxvault_record(raw)
    assert result.text == "full late needle"
    assert result.raw_payload == raw


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (403, b"<main>Access denied</main>", "blocked"),
        (429, b"<main>Rate limited</main>", "retryable"),
        (200, b"<html><script>app()</script></html>", "empty"),
    ],
)
def test_failed_extraction_is_not_searchable(tmp_path: Path, status, body, expected):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, links=(SourceLink(url="https://example.com/a"),)))
    page = LinkExtractor().extract_bytes("https://example.com/a", body, status=status)
    assert page.evidence_status == expected
    db.store_link_extraction(db.list_links()[0]["id"], page)
    assert not [d for d in db.iter_documents() if d.kind == "linked_page"]
    assert db.evidence("1")["links"][0]["evidence_status"] == expected


def test_shared_link_enrichment_is_attached_to_every_parent(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for i in (1, 2):
        db.upsert_source_bookmark(post(i, links=(SourceLink(url="https://example.com/a"),)))

    class Extractor:
        def extract(self, url):
            return LinkExtractor().extract_bytes(
                url, b"<article>A durable fixture needle with useful source content.</article>"
            )

    c = EnrichmentCoordinator(db, tmp_path, link_extractor=Extractor())
    c.enqueue_all()
    c.process(budget=10)
    assert {r.tweet_id for r in SearchService(db).search("needle")} == {"1", "2"}


def test_thread_refresh_and_removed_article_are_not_stale(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        post(1, conversation_id="c", raw_payload={"article": {"content_text": "oldneedle"}})
    )
    c = EnrichmentCoordinator(db, tmp_path)
    c.enqueue_all()
    c.process(budget=10)
    db.upsert_source_bookmark(post(2, conversation_id="c", text="newneedle"))
    c.enqueue_all()
    c.process(budget=10)
    assert any("newneedle" in d.text for d in db.iter_documents() if d.kind == "thread")
    db.upsert_source_bookmark(post(1, conversation_id="c", raw_payload={"edit": 2}))
    assert not SearchService(db).search("oldneedle kind:x_article")
    assert db.evidence("1")["historical_documents"]


def test_domain_is_exact_or_dot_subdomain(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for i, url in enumerate(
        ["https://github.com/a", "https://docs.github.com/a", "https://github.com.evil.example/a"]
    ):
        db.upsert_source_bookmark(post(i, links=(SourceLink(url=url),)))
    assert {r.tweet_id for r in SearchService(db).search("domain:github.com")} == {"0", "1"}


def test_removed_queued_link_cannot_become_current(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, links=(SourceLink(url="https://example.com/a"),)))

    class Forbidden:
        def extract(self, url):
            raise AssertionError("removed link must not be fetched")

    c = EnrichmentCoordinator(db, tmp_path, link_extractor=Forbidden())
    c.enqueue_all()
    db.upsert_source_bookmark(post(1, raw_payload={"edit": 2}))
    c.process(budget=10)
    assert not SearchService(db).search("removedneedle kind:linked_page")
    assert not db.list_links("1")


def test_changed_media_url_clears_old_local_file(tmp_path: Path):
    from xbookmark.models import SourceMedia

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    old = SourceMedia(
        media_id="m",
        media_type="photo",
        source_url="https://example.com/old",
        local_source_path="/fixture/old.png",
    )
    db.upsert_source_bookmark(post(1, media=(old,)))
    new = old.model_copy(
        update={"source_url": "https://example.com/new", "local_source_path": None}
    )
    db.upsert_source_bookmark(post(1, media=(new,), raw_payload={"edit": 2}))
    assert db.get_media("m")["local_source_path"] is None


def test_cached_link_keeps_actual_fetch_time(tmp_path: Path):
    from dataclasses import replace

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for i in (1, 2):
        db.upsert_source_bookmark(post(i, links=(SourceLink(url="https://example.com/a"),)))
    page = replace(
        LinkExtractor().extract_bytes(
            "https://example.com/a", b"<main>Original source text</main>"
        ),
        fetched_at="2026-01-01T00:00:00+00:00",
    )
    db.store_link_extraction(db.list_links("1")[0]["id"], page)

    class Forbidden:
        def extract(self, url):
            raise AssertionError("cache should be used")

    c = EnrichmentCoordinator(db, tmp_path, link_extractor=Forbidden())
    c.enqueue_all()
    c.process(budget=10)
    assert db.list_links("2")[0]["crawled_at"] == "2026-01-01T00:00:00+00:00"


def test_evidence_budget_does_not_dump_transcript_segments(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1))
    db.upsert_document(
        "transcript:m",
        "1",
        "media_transcript",
        "a" * 10000,
        {"segments": [{"text": "secretfixture" * 1000}], "processor": "fixture"},
        "hash",
    )
    evidence = db.evidence("1", max_chars=1, document_id="transcript:m")
    assert sum(len(d["text"]) for d in evidence["documents"]) == 1
    assert "secretfixture" not in str(evidence)
    assert evidence["documents"][0]["provenance"]["segment_count"] == 1


def test_oversized_document_does_not_exceed_vector_budget(tmp_path: Path):
    from xbookmark.index.reindex import ReindexService

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, text="x" * 16000))

    class Forbidden:
        def index_documents(self, docs):
            raise AssertionError("document exceeds complete vector work budget")

    assert ReindexService(db, Forbidden()).run(max_documents=1) == 0
    assert list(db.iter_documents(dirty_only=True))


def test_full_rebuild_includes_clean_documents_and_failure_keeps_dirty_state(tmp_path: Path):
    from xbookmark.index.reindex import ReindexService

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1))

    class Index:
        def index_documents(self, docs):
            return len(docs)

        def rebuild(self, docs):
            self.ids = [d.document_id for d in docs]
            return len(docs)

    index = Index()
    service = ReindexService(db, index)
    service.run()
    assert not list(db.iter_documents(dirty_only=True))
    assert service.run(full=True) == 1
    assert index.ids == ["tweet:1"]

    class Failed(Index):
        def rebuild(self, docs):
            raise RuntimeError("fixture")

    db.upsert_source_bookmark(post(1, text="changed", raw_payload={"edit": 2}))
    with pytest.raises(RuntimeError):
        ReindexService(db, Failed()).run(full=True)
    assert list(db.iter_documents(dirty_only=True))


def test_semantic_filters_apply_before_parent_fusion(tmp_path: Path):
    from xbookmark.models import IndexHit

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1))
    db.upsert_document("linked_page:1", "1", "linked_page", "actual source", {}, "h")

    class Index:
        def search(self, query, limit):
            return [
                IndexHit(document_id="tweet:1", parent_tweet_id="1", kind="tweet", dense_rank=1),
                IndexHit(
                    document_id="linked_page:1",
                    parent_tweet_id="1",
                    kind="linked_page",
                    dense_rank=2,
                ),
            ]

    results = SearchService(db, hybrid_index=Index()).search("paraphrase kind:linked_page")
    assert [r.tweet_id for r in results] == ["1"]
    assert results[0].matched_document_id == "linked_page:1"


def test_semantic_failure_keeps_exact_evidence_and_reports_degradation(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, text="needle"))

    class Failed:
        def search(self, *args, **kwargs):
            raise RuntimeError("sensitive fixture should not print")

    service = SearchService(db, hybrid_index=Failed())
    assert service.search("needle")[0].tweet_id == "1"
    assert service.warnings == ["text semantic backend unavailable: RuntimeError"]


def test_removed_visual_cannot_reappear_from_disposable_index(tmp_path: Path):
    from xbookmark.models import IndexHit, SourceMedia

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        post(
            1,
            media=(
                SourceMedia(media_id="m", media_type="photo", source_url="https://example.com/m"),
            ),
        )
    )
    db.upsert_source_bookmark(post(1, raw_payload={"edit": 2}))

    class Visual:
        def search(self, *args):
            return [
                IndexHit(
                    document_id="visual:m",
                    parent_tweet_id="1",
                    matched_media_id="m",
                    content_hash="old",
                    matched_modalities=("visual",),
                )
            ]

    assert not SearchService(db, visual_index=Visual()).search("unmatched")


def test_chunked_posts_remain_on_memory_map_with_current_hash(tmp_path: Path):
    pytest.importorskip("lancedb")
    from xbookmark.index.hybrid import LanceHybridIndex
    from xbookmark.index.reindex import ReindexService
    from xbookmark.memory_map import _tweet_vectors

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    for i in (1, 2, 3):
        db.upsert_source_bookmark(post(i, text=("long text " * 250)))

    class Embeddings:
        model_id = "fixture"

        def embed(self, texts):
            return [[1.0, 0.5, 0.25] for _ in texts]

    index = LanceHybridIndex(tmp_path / "lancedb", Embeddings())
    ReindexService(db, index).run(max_documents=20)
    ids, vectors, dimension = _tweet_vectors(tmp_path / "lancedb")
    assert set(ids) == {"1", "2", "3"}
    assert vectors.shape == (3, 3)
    assert dimension == 3


def test_failed_full_rebuild_preserves_previous_small_index(tmp_path: Path):
    pytest.importorskip("lancedb")
    from xbookmark.index.hybrid import LanceHybridIndex
    from xbookmark.index.reindex import ReindexService

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1))

    class Embeddings:
        model_id = "fixture"

        def embed(self, texts):
            return [[1.0, 0.5, 0.25] for _ in texts]

    index = LanceHybridIndex(tmp_path / "lancedb", Embeddings())
    ReindexService(db, index).run()
    before = index._open_table().to_arrow().to_pylist()

    class Failure(Embeddings):
        def embed(self, texts):
            raise RuntimeError("fixture model unavailable")

    with pytest.raises(RuntimeError):
        ReindexService(db, LanceHybridIndex(tmp_path / "lancedb", Failure())).run(full=True)
    assert index._open_table().to_arrow().to_pylist() == before


def test_edit_during_media_download_cannot_attach_old_bytes(tmp_path: Path):
    from types import SimpleNamespace

    from xbookmark.models import SourceMedia

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    old = SourceMedia(media_id="m", media_type="photo", source_url="https://example.com/old")
    db.upsert_source_bookmark(post(1, media=(old,)))

    class Downloader:
        def download(self, url):
            db.upsert_source_bookmark(
                post(
                    1,
                    media=(old.model_copy(update={"source_url": "https://example.com/new"}),),
                    raw_payload={"edit": 2},
                )
            )
            return SimpleNamespace(relative_path="old.png", sha256="oldhash")

    c = EnrichmentCoordinator(db, tmp_path, downloader=Downloader())
    c.enqueue_all()
    c.process(budget=2)
    assert db.get_media("m")["source_url"] == "https://example.com/new"
    assert db.get_media("m")["file_sha256"] is None
    assert not SearchService(db).search("oldneedle")


def test_removed_folders_are_history_not_current_filters(tmp_path: Path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, collections=("Old",)))
    db.upsert_source_bookmark(post(1, collections=("New",), raw_payload={"edit": 2}))
    assert not SearchService(db).search("folder:Old")
    assert SearchService(db).search("folder:New")
    assert db.evidence("1")["historical_folders"] == ["Old"]


def test_related_retains_valid_child_after_stale_same_parent_hit(tmp_path: Path):
    from xbookmark.models import IndexHit

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1))
    db.upsert_source_bookmark(post(2))
    db.upsert_document("linked:2", "2", "linked_page", "actual", {}, "current")

    class Index:
        def search(self, query, limit):
            return [
                IndexHit(
                    document_id="tweet:2", parent_tweet_id="2", content_hash="old", dense_rank=1
                ),
                IndexHit(
                    document_id="linked:2",
                    parent_tweet_id="2",
                    content_hash="current",
                    kind="linked_page",
                    dense_rank=2,
                ),
            ]

    assert SearchService(db, hybrid_index=Index()).related("1")[0].matched_document_id == "linked:2"


def test_same_url_new_local_path_invalidates_derived_media(tmp_path: Path):
    from types import SimpleNamespace

    from xbookmark.models import SourceMedia

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    old = SourceMedia(
        media_id="m",
        media_type="photo",
        source_url="https://example.com/same",
        local_source_path="/fixture/old.png",
    )
    db.upsert_source_bookmark(post(1, media=(old,)))
    db.store_media_asset("m", SimpleNamespace(relative_path="old.png", sha256="oldhash"))
    db.store_media_text(
        "m",
        kind="image_ocr",
        text="oldneedle",
        provenance={"input_sha256": "oldhash"},
        content_hash="oldtext",
    )
    new = old.model_copy(update={"local_source_path": "/fixture/new.png"})
    db.upsert_source_bookmark(post(1, media=(new,), raw_payload={"edit": 2}))
    assert db.get_media("m")["file_sha256"] is None
    assert db.get_media("m")["ocr_text"] is None
    assert db.get_media("m")["local_source_path"] == "/fixture/new.png"
    assert not SearchService(db).search("oldneedle")


def test_visual_related_source_centroid_excludes_unvalidated_media(tmp_path: Path):
    pytest.importorskip("lancedb")
    from xbookmark.index.visual import LanceVisualIndex, VisualImageRecord

    class Embeddings:
        text_model_id = image_model_id = "fixture"
        dimension = 3

        def embed_images(self, paths):
            return [[1.0, 0.0, 0.0] for _ in paths]

        def query_embed(self, text):
            return [1.0, 0.0, 0.0]

    rows = [VisualImageRecord("m", "1", tmp_path / "fake.png", "oldhash", "visual-v1")]
    index = LanceVisualIndex(
        tmp_path / "lancedb", Embeddings(), current_media=lambda media, parent, digest: False
    )
    index.index_images(rows)
    assert index.related("1", 5) == []


def test_competing_media_attachment_rejects_older_inflight_result(tmp_path: Path):
    from types import SimpleNamespace

    from xbookmark.models import SourceMedia

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    media = SourceMedia(media_id="m", media_type="photo", source_url="https://example.com/same")
    db.upsert_source_bookmark(post(1, media=(media,)))

    class Downloader:
        def download(self, url):
            db.store_media_asset("m", SimpleNamespace(relative_path="new.png", sha256="newhash"))
            return SimpleNamespace(relative_path="old.png", sha256="oldhash")

    c = EnrichmentCoordinator(db, tmp_path, downloader=Downloader())
    c.enqueue_all()
    c.process(budget=1)
    assert db.get_media("m")["file_sha256"] == "newhash"
    assert db.get_media("m")["local_relative_path"] == "new.png"


def test_edit_during_embedding_remains_dirty_for_next_pass(tmp_path: Path):
    from xbookmark.index.reindex import ReindexService

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(1, text="before"))

    class Index:
        called = False

        def index_documents(self, documents):
            if not self.called:
                self.called = True
                db.upsert_source_bookmark(post(1, text="after", raw_payload={"edit": 2}))
            return len(documents)

    ReindexService(db, Index()).run(max_documents=1)
    assert [d.text for d in db.iter_documents(dirty_only=True)] == ["after"]
