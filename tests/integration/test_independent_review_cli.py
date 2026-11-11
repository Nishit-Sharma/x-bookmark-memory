"""Primary CLI/evidence paths with inert providers and synthetic archives."""

from types import SimpleNamespace

from typer.testing import CliRunner

import xbookmark.cli as cli
from xbookmark.db import ArchiveDB
from xbookmark.enrich.coordinator import EnrichmentCoordinator
from xbookmark.enrich.ocr import OCRResult
from xbookmark.export.jsonl import export_jsonl
from xbookmark.export.markdown import export_markdown
from xbookmark.index.visual import LanceVisualIndex
from xbookmark.ingest.sync import SyncService
from xbookmark.models import SourceAuthor, SourceBookmark, SourceLink, SourceMedia
from xbookmark.search.service import SearchService


def bookmark(tweet_id="1", **kw):
    return SourceBookmark(
        tweet_id=tweet_id,
        canonical_url=f"https://x.com/u/status/{tweet_id}",
        author=SourceAuthor(author_id="u", username="fixture", display_name="Fixture"),
        raw_payload=kw.pop("raw_payload", {}),
        **kw,
    )


def test_ir01_cli_and_exports_redact_all_recognizable_markers(tmp_path, monkeypatch):
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "no-config.toml"))
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    text = "needle Read https://example.com/?token=EMBEDMARKER&keep=yes for details"
    db.upsert_source_bookmark(
        bookmark(
            text=text,
            raw_payload={"api_key": "RAWMARKER"},
            links=(
                SourceLink(url="https://example.com/?api_key=APIMARKER"),
                SourceLink(
                    url="https://example.com/?X-Goog-Credential=CREDMARKER&X-Goog-Signature=SIGNMARKER"
                ),
            ),
        )
    )
    # Retention is deliberately lossless; only public output is redacted.
    assert db.get_bookmark("1")["raw_payload"]["api_key"] == "RAWMARKER"
    export_jsonl(db, tmp_path / "export.jsonl")
    export_markdown(db, tmp_path / "notes")
    db.close()
    runner = CliRunner()
    show = runner.invoke(cli.app, ["show", "1", "--data-dir", str(tmp_path)])
    search = runner.invoke(cli.app, ["search", "needle", "--data-dir", str(tmp_path)])
    assert show.exit_code == search.exit_code == 0, (show.output, search.output)
    outputs = [
        show.stdout,
        search.stdout,
        (tmp_path / "export.jsonl").read_text(),
        (tmp_path / "notes/1.md").read_text(),
    ]
    assert all(
        marker not in output
        for marker in ("EMBEDMARKER", "RAWMARKER", "APIMARKER", "CREDMARKER", "SIGNMARKER")
        for output in outputs
    )


def test_ir08_empty_ocr_worker_attempt_and_failure_are_reported(tmp_path):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        bookmark(
            text="fixture",
            media=(
                SourceMedia(
                    media_id="m", media_type="photo", source_url="https://example.com/image"
                ),
            ),
        )
    )
    (tmp_path / "fake.bin").write_bytes(b"not a real image")
    db.store_media_asset("m", SimpleNamespace(relative_path="fake.bin", sha256="synthetic"))

    class EmptyOCR:
        def process(self, path):
            return OCRResult(text="", engine="fake", version="1")

    c = EnrichmentCoordinator(db, tmp_path, ocr_processor=EmptyOCR())
    c._enqueue_image_ocr("m")
    result = c.process(budget=1, tweet_ids=["1"])
    assert result.completed == 1 and db.evidence("1")["media"][0]["ocr_status"] == "empty"
    assert c._enqueue_image_ocr("m") == 0
    db.connection.execute("UPDATE documents SET active=0 WHERE kind='image_ocr'")
    db.connection.execute("UPDATE jobs SET status='failed' WHERE kind='ocr'")
    db.connection.commit()
    assert db.evidence("1")["media"][0]["ocr_status"] == "failed"


def test_ir05_visual_search_and_related_keep_current_same_parent_image(tmp_path, monkeypatch):
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        bookmark(
            "p",
            text="saved post",
            media=tuple(
                SourceMedia(media_id=m, media_type="photo", source_url=f"https://example.com/{m}")
                for m in ("stale", "fresh")
            ),
        )
    )
    db.upsert_source_bookmark(bookmark("seed", text="modern dashboard"))
    db.store_media_asset("stale", SimpleNamespace(relative_path="not-read", sha256="replaced"))
    db.store_media_asset("fresh", SimpleNamespace(relative_path="not-read", sha256="new"))
    rows = [
        dict(
            media_id=m,
            parent_tweet_id="p",
            source_hash=h,
            text_model_id="fake",
            image_model_id="fake",
            dimension=2,
            vector=[1.0, 0.0],
        )
        for m, h in [("stale", "old"), ("fresh", "new")]
    ]

    class Table:
        def search(self, *a, **kw):
            return self

        def limit(self, *a):
            return self

        def to_list(self):
            return rows

        def to_arrow(self):
            return self

        def to_pylist(self):
            return rows

    class Embeddings:
        text_model_id = "fake"
        image_model_id = "fake"
        dimension = 2

        def query_embed(self, text):
            return [1.0, 0.0]

    index = LanceVisualIndex(tmp_path / "unused", Embeddings(), current_media=db.current_visual)
    monkeypatch.setattr(index, "_open_table", lambda: Table())
    service = SearchService(db, visual_index=index)
    assert [r.tweet_id for r in service.search("modern dashboard") if r.tweet_id != "seed"] == ["p"]
    assert [r.tweet_id for r in service.related("seed")] == ["p"]


def test_ir03_normal_sync_rebuilds_peers_after_member_append_and_move(tmp_path, monkeypatch):
    # SyncService itself only supplies changed IDs; coordinator must expand derivation dependents.
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    c = EnrichmentCoordinator(db, tmp_path)
    monkeypatch.setattr("xbookmark.ingest.sync.build_enrichment_coordinator", lambda *a: c)

    class Source:
        name = "fixture"
        rows = []

        def iter_bookmarks(self, cursor):
            return iter(self.rows)

        def checkpoint(self):
            return None

    source = Source()
    sync = SyncService(db, tmp_path)
    source.rows = [bookmark(text="root", conversation_id="c")]
    sync.run(source, enrich=True, enrich_budget=10)
    source.rows = [bookmark("2", text="memberneedle", conversation_id="c")]
    sync.run(source, enrich=True, enrich_budget=10)
    assert {r.tweet_id for r in SearchService(db).search("memberneedle kind:thread")} == {"1", "2"}
    source.rows = [bookmark("2", text="moved", conversation_id="d")]
    sync.run(source, enrich=True, enrich_budget=10)
    assert not SearchService(db).search("memberneedle kind:thread")


def test_ir02_and_ir11_recall_reports_no_embedding_gate_without_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("XBOOKMARK_TEXT_SEARCH_ONLY", "1")
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "missing-config.toml"))
    monkeypatch.delenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", raising=False)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout="--backfill --limit --skip-enrich")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", run)
    result = CliRunner().invoke(cli.app, ["recall", "needle", "--data-dir", str(tmp_path / "data")])
    assert result.exit_code == 2
    assert "cannot disable automatic embedding; no sync attempted" in result.stderr
    assert len(calls) == 1 and "--help" in calls[0]
    db = ArchiveDB.open(tmp_path / "data/archive.sqlite3")
    assert db.count("bookmarks") == 0
    assert not db.connection.execute("SELECT * FROM sync_receipts").fetchall()
