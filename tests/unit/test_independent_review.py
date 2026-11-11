"""Independent-review regressions: synthetic data and providers only."""

import json
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.enrich.links import LinkExtractor
from xbookmark.evidence import redacted, safe_error
from xbookmark.index.visual import LanceVisualIndex
from xbookmark.ingest.official_api import OfficialXAPISource
from xbookmark.ingest.scrollmark import ScrollmarkSource
from xbookmark.ingest.tweetxvault import TweetxvaultSource
from xbookmark.ingest.xarchive import normalize_xarchive_record
from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink, SourceMedia
from xbookmark.search.filters import parse_query
from xbookmark.search.service import SearchService


def post(i="1", text="post", conversation="c", revision=1, **kw):
    return SourceBookmark(
        tweet_id=i,
        canonical_url=f"https://x.com/fixture/status/{i}",
        text=text,
        conversation_id=conversation,
        author=SourceAuthor(author_id="u", username="fixture", display_name="Fixture"),
        raw_payload={"id": i, "text": text, "views": revision},
        source_adapter="fixture",
        **kw,
    )


@pytest.mark.parametrize(
    "key", ["token", "api_key", "X-Goog-Credential", "X-Goog-Signature", "access_token"]
)
def test_ir01_embedded_credentials_and_fragments(key):
    payload = {
        "text": f"Read https://example.com/a?keep=yes&{key}=SYNTHETICMARKER then https://example.com/b#{key}=FRAGMENTMARKER",
        "raw_payload": {key: "RAWMARKER"},
    }
    clean = json.dumps(redacted(payload))
    assert all(marker not in clean for marker in ("SYNTHETICMARKER", "FRAGMENTMARKER", "RAWMARKER"))
    assert "keep=yes" in clean and "Read " in clean


def test_ir02_recall_refuses_upstream_without_no_embedding_capability(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return SimpleNamespace(stdout="--backfill --limit --skip-enrich")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    with pytest.raises(RuntimeError, match="embedding"):
        list(TweetxvaultSource(executable="synthetic-tweetxvault").iter_bookmarks(None))
    assert len(calls) == 1 and "--help" in calls[0]


def thread_rows(db):
    return [
        dict(r)
        for r in db.connection.execute("SELECT * FROM documents WHERE kind='thread' AND active=1")
    ]


def test_ir03_threads_rebuild_after_metadata_reversion_append_and_move(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    c = EnrichmentCoordinator(db, tmp_path)
    for revision, text in enumerate(("alpha", "alpha", "beta", "alpha"), 1):
        db.upsert_source_bookmark(post(text=text, revision=revision))
        c.enqueue_all(["1"])
        c.process(budget=20)
        assert len(thread_rows(db)) == 1 and text in thread_rows(db)[0]["text"]
    db.upsert_source_bookmark(post("2", text="memberneedle"))
    c.enqueue_all(["2"])
    c.process(budget=20)
    assert len(thread_rows(db)) == 2
    assert all("memberneedle" in r["text"] for r in thread_rows(db))
    db.upsert_source_bookmark(post("2", text="moved", conversation="d", revision=2))
    c.enqueue_all(["2"])
    c.process(budget=20)
    assert len(thread_rows(db)) == 2
    assert not SearchService(db).search("memberneedle kind:thread")
    assert (
        next(r for r in thread_rows(db) if r["parent_tweet_id"] == "1")["text"] == "@fixture: alpha"
    )


@pytest.mark.parametrize("failure", [TimeoutError, httpx.ConnectError, ValueError])
def test_ir04_failed_refresh_deactivates_previous_evidence(tmp_path, failure):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    url = "https://example.com/article"
    db.upsert_source_bookmark(post(links=(SourceLink(url=url),)))
    page = LinkExtractor().extract_bytes(url, b"<article>oldneedle accepted content</article>")
    db.store_link_extraction(db.list_links()[0]["id"], page)

    class Failed:
        def extract(self, url):
            raise failure("never publish this diagnostic")

    c = EnrichmentCoordinator(db, tmp_path, link_extractor=Failed())
    c.enqueue_all(["1"], refresh_links=True)
    result = c.process(budget=10)
    assert result.failed == 1
    evidence = db.evidence("1")["links"][0]
    assert evidence["evidence_status"] in {"retryable", "failed"}
    assert evidence["http_status"] is None
    assert not SearchService(db).search("oldneedle kind:linked_page")
    assert db.list_links()[0]["extracted_text"] == page.text


def test_ir05_validate_visual_before_parent_dedup(tmp_path):
    rows = [{"media_id": m, "parent_tweet_id": "p", "source_hash": m} for m in ("old", "new")]

    class Query:
        def limit(self, n):
            return self

        def to_list(self):
            return rows

    class Table:
        def search(self, *a, **kw):
            return Query()

    index = LanceVisualIndex(tmp_path, SimpleNamespace(), current_media=lambda m, p, h: m == "new")
    index._encoder_matches = lambda row: True
    assert [r.matched_media_id for r in index._search_vector(Table(), [0.0], 10)] == ["new"]


def test_ir06_official_note_link_entities_merge_and_dedupe():
    url = {"url": "https://t.co/n", "expanded_url": "https://example.com/note"}
    raw = {
        "id": "1",
        "author_id": "u",
        "text": "preview",
        "note_tweet": {"text": "long note", "entities": {"urls": [url]}},
        "entities": {"urls": [{"url": "https://example.com/ordinary"}]},
    }
    with httpx.Client(
        base_url="https://api.fixture",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"data": [raw]})),
    ) as client:
        bookmark = list(
            OfficialXAPISource(user_id="u", access_token="synthetic", client=client).iter_bookmarks(
                None
            )
        )[0]
    assert bookmark.text == "long note"
    assert {link.url for link in bookmark.links} == {
        "https://example.com/note",
        "https://example.com/ordinary",
    }


def test_ir07_both_import_formats_preserve_long_note(tmp_path):
    raw = {
        "id": "1",
        "text": "preview",
        "full_text": "short full preview",
        "note_tweet_text": "long lateonlyneedle",
        "user": {"id": "u", "screen_name": "fixture"},
    }
    assert normalize_xarchive_record(raw).text == raw["note_tweet_text"]
    path = tmp_path / "scrollmark.json"
    path.write_text(json.dumps([raw]))
    assert list(ScrollmarkSource(path).iter_bookmarks(None))[0].text == raw["note_tweet_text"]


@pytest.mark.parametrize(
    "kind,status", [("image_ocr", "ocr_status"), ("media_transcript", "transcript_status")]
)
def test_ir08_empty_attempt_is_distinct_from_not_attempted(tmp_path, kind, status):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        post(
            media=(
                SourceMedia(media_id="m", source_url="https://example.com/m", media_type="image"),
            )
        )
    )
    assert db.evidence("1")["media"][0][status] == "not_attempted"
    db.store_media_text(
        "m", kind=kind, text="", provenance={"processor": "fake"}, content_hash="empty"
    )
    assert db.evidence("1")["media"][0][status] == "empty"


def test_ir09_link_match_source_url_is_resolved_article(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(post(links=(SourceLink(url="https://example.com/original"),)))
    db.store_link_extraction(
        db.list_links()[0]["id"],
        LinkExtractor().extract_bytes(
            "https://example.com/original",
            b"<article>articleonlyneedle</article>",
            resolved_url="https://example.com/resolved",
        ),
    )
    hit = SearchService(db).search("articleonlyneedle kind:linked_page")[0]
    assert hit.source_url == "https://example.com/resolved"
    assert hit.canonical_url == "https://x.com/fixture/status/1"


def test_ir10_filter_dates_use_utc_consistently(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        post(bookmarked_at=datetime.fromisoformat("2026-01-02T00:30:00+02:00"))
    )
    service = SearchService(db)
    result = db.search_result_for_tweet("1")
    assert result is not None
    assert db.search(parse_query("before:2026-01-02"))
    assert service._matches_filters(result, parse_query("before:2026-01-02"))
    assert not service._matches_filters(result, parse_query("after:2026-01-01"))
    from xbookmark.models import IndexHit

    class Semantic:
        def search(self, query, limit):
            doc = next(d for d in db.iter_documents() if d.kind == "tweet")
            return [
                IndexHit(
                    document_id=doc.document_id,
                    content_hash=doc.content_hash,
                    parent_tweet_id="1",
                    kind="tweet",
                )
            ]

    assert [r.tweet_id for r in service.search("post before:2026-01-02")] == ["1"]
    assert [
        r.tweet_id
        for r in SearchService(db, hybrid_index=Semantic()).search("post before:2026-01-02")
    ] == ["1"]


@pytest.mark.parametrize(
    "message",
    [
        "official API HTTP 401; no checkpoint committed",
        "official API HTTP 503; no checkpoint committed",
        "tweetxvault lacks required bounded-sync capabilities; no sync attempted",
        "tweetxvault sync bookmarks timed out",
    ],
)
def test_ir11_preserve_known_safe_failure_reason(message):
    assert safe_error(RuntimeError(message)) == message
    assert "PRIVATE" not in safe_error(RuntimeError("PRIVATE https://example.com/?token=SECRET"))
