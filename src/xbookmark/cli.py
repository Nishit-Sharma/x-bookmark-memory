from __future__ import annotations

import json
import os
import sqlite3
import webbrowser
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer

from xbookmark.author_threads import bounded_thread_evidence, inspect_author_thread
from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.doctor import Doctor
from xbookmark.enrich.coordinator import (
    StaticImageProcessingSummary,
    build_enrichment_coordinator,
)
from xbookmark.evidence import archive_status, redacted, safe_error
from xbookmark.export.backup import create_backup, restore_backup
from xbookmark.export.jsonl import export_jsonl
from xbookmark.export.markdown import export_markdown
from xbookmark.index.embeddings import (
    FastEmbedProvider,
    OptionalFeatureUnavailable,
    Siglip2VisualProvider,
)
from xbookmark.index.hybrid import LanceHybridIndex
from xbookmark.index.reindex import ReindexService
from xbookmark.index.visual import LanceVisualIndex
from xbookmark.ingest.base import BookmarkSource
from xbookmark.ingest.official_api import OfficialXAPISource
from xbookmark.ingest.scrollmark import ScrollmarkSource
from xbookmark.ingest.sync import SyncService, SyncSummary
from xbookmark.ingest.tweetxvault import TweetxvaultSource
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.memory_map import build_memory_map
from xbookmark.paths import ArchivePaths
from xbookmark.search.service import SearchService
from xbookmark.visual_benchmark import load_visual_anchors, run_visual_benchmark

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
import_app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
export_app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
app.add_typer(import_app, name="import")
app.add_typer(export_app, name="export")

_FOREGROUND_IMAGE_BUDGET = 100


def _db(data_dir: Path | None = None) -> ArchiveDB:
    settings = Settings.load()
    root = data_dir or settings.data_dir
    path = root / "archive.sqlite3"
    if path.exists():
        status = archive_status(path)
        if status.get("archive") == "snapshot_required":
            raise RuntimeError("active WAL; wait for writer and inspect a quiescent snapshot")
        if status.get("schema_version") != "2":
            raise RuntimeError(
                "legacy archive requires explicit migrate command after backup; no migration "
                "attempted"
            )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return ArchiveDB.open(path)


@app.command("status")
def status_command(data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None) -> None:
    """Read metadata without creating or migrating an archive or loading models."""
    root = (data_dir or Settings.load().data_dir).resolve()
    try:
        typer.echo(json.dumps(archive_status(root / "archive.sqlite3")))
    except (OSError, sqlite3.Error) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc


@app.command("migrate")
def migrate_command(
    data_dir: Annotated[Path, typer.Option("--data-dir")],
    confirm: Annotated[bool, typer.Option("--confirm")] = False,
) -> None:
    """Explicit additive schema upgrade; back up and review repair plan first."""
    if not confirm:
        typer.echo("Migration not applied; review backup and use --confirm", err=True)
        raise typer.Exit(code=2)
    with closing(ArchiveDB.open(data_dir / "archive.sqlite3")):
        pass
    typer.echo("schema=2; existing evidence has not been revalidated or reindexed")


@app.command("init")
def init_archive(
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    typer.echo(str(db.path))
    db.close()


@import_app.command("xarchive")
def import_xarchive(
    file: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    inserted = 0
    updated = 0
    for bookmark in XArchiveSource(file).iter_bookmarks(None):
        result = db.upsert_source_bookmark(bookmark)
        inserted += int(result.inserted)
        updated += int(result.updated)
    typer.echo(f"inserted={inserted} updated={updated}")
    db.close()


@import_app.command("scrollmark")
def import_scrollmark(
    file: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    inserted = 0
    updated = 0
    for bookmark in ScrollmarkSource(file).iter_bookmarks(None):
        result = db.upsert_source_bookmark(bookmark)
        inserted += int(result.inserted)
        updated += int(result.updated)
    typer.echo(f"inserted={inserted} updated={updated}")
    db.close()


def _sync_source(settings: Settings, source_name: str) -> BookmarkSource:
    if source_name == "tweetxvault":
        if settings.tweetxvault_export_path is not None:
            return TweetxvaultSource(export_path=settings.tweetxvault_export_path)
        return TweetxvaultSource(
            executable=settings.tweetxvault_executable,
            source_runtime=settings.tweetxvault_source_runtime,
            browser=settings.tweetxvault_browser,
            profile_path=settings.tweetxvault_profile_path,
            timeout_seconds=settings.tweetxvault_timeout_seconds,
        )
    if source_name == "official_api":
        if not settings.x_api_user_id or not settings.x_api_access_token:
            raise ValueError(
                "official_api requires XBOOKMARK_X_API_USER_ID and XBOOKMARK_X_API_ACCESS_TOKEN"
            )
        return OfficialXAPISource(
            user_id=settings.x_api_user_id,
            access_token=settings.x_api_access_token,
        )
    raise ValueError(f"unsupported sync source: {source_name}")


def _run_sync(
    db: ArchiveDB,
    settings: Settings,
    *,
    source_name: str,
    enrich: bool,
    enrich_budget: int,
) -> SyncSummary:
    adapter = _sync_source(settings, source_name)
    summary = SyncService(
        db,
        db.path.parent,
        settings=settings.model_copy(update={"data_dir": db.path.parent}),
    ).run(
        adapter,
        source_name=source_name,
        enrich=enrich,
        enrich_budget=enrich_budget,
    )
    index_state: dict[str, object] = {"status": "not_enabled", "indexed_this_run": 0}
    if not summary.already_running and (index := _hybrid_if_available(db)) is not None:
        try:
            count = ReindexService(db, index).run(max_documents=100)
            index_state = {"status": "updated", "indexed_this_run": count}
        except Exception as exc:
            index_state = {"status": "unavailable", "error_class": safe_error(exc)}
            typer.echo(f"text_index: unavailable ({safe_error(exc)}); SQLite retained", err=True)
    if summary.receipt:
        index_state["dirty_remaining"] = db.connection.execute(
            "SELECT count(*) FROM documents WHERE active=1 AND dirty=1"
        ).fetchone()[0]
        summary.receipt.update(
            {
                "text_index": index_state,
                "visual_index": {"status": "not_refreshed", "coverage": "unknown"},
                "enrichment": {
                    "queued": summary.queued,
                    "completed_jobs": summary.enriched,
                    "failed_jobs": summary.failed_enrichment,
                    "coverage": "partial_or_not_attempted",
                },
            }
        )
        with db.connection:
            db.connection.execute(
                "UPDATE sync_receipts SET receipt_json=? WHERE run_id=?",
                (json.dumps(summary.receipt), summary.receipt["run_id"]),
            )
    return summary


def _sync_message(summary: SyncSummary) -> str:
    if summary.already_running:
        return "already running"
    return (
        f"inserted={summary.inserted} updated={summary.updated} queued={summary.queued} "
        f"enriched={summary.enriched} failed={summary.failed_enrichment}"
    )


def _static_image_message(summary: StaticImageProcessingSummary) -> str:
    status = "complete" if summary.coverage.complete else "incomplete"
    return (
        f"queued={summary.queued} claimed={summary.claimed} completed={summary.completed} "
        f"failed={summary.failed} text_indexed={summary.text_indexed} "
        f"visual_coverage={status} eligible={summary.coverage.eligible} "
        f"downloaded={summary.coverage.downloaded} indexed={summary.coverage.indexed}"
    )


def _run_foreground_images(db: ArchiveDB, settings: Settings) -> None:
    """Process newly discovered static images without blocking text-only behavior."""
    try:
        summary = build_enrichment_coordinator(db, settings).process_static_images(
            budget=_FOREGROUND_IMAGE_BUDGET,
            visual_index=_visual(db),
            document_index=_hybrid_if_available(db),
        )
    except Exception as exc:
        typer.echo(f"images: visual_coverage=incomplete error={safe_error(exc)}", err=True)
        return
    if (
        summary.queued
        or summary.claimed
        or summary.failed
        or summary.errors
        or not summary.coverage.complete
    ):
        typer.echo(f"images: {_static_image_message(summary)}", err=True)
    for error in summary.errors:
        typer.echo(f"images: {error}", err=True)


def _sync_and_process_images(
    db: ArchiveDB,
    settings: Settings,
    *,
    source_name: str,
    enrich: bool,
    enrich_budget: int,
    report_sync: bool,
) -> SyncSummary:
    summary = _run_sync(
        db,
        settings,
        source_name=source_name,
        enrich=enrich,
        enrich_budget=enrich_budget,
    )
    if summary.already_running:
        raise RuntimeError("bookmark sync is already running; retry when it finishes")
    if report_sync:
        typer.echo(f"sync: {_sync_message(summary)}", err=True)
    if summary.receipt:
        typer.echo("receipt: " + json.dumps(redacted(summary.receipt)), err=True)
    # Media work is explicit; import/recall must not initiate archive-wide inference.
    return summary


@app.command("sync")
def sync(
    source: Annotated[str | None, typer.Option("--source")] = None,
    enrich: Annotated[bool, typer.Option("--enrich/--no-enrich")] = False,
    enrich_budget: Annotated[int, typer.Option("--enrich-budget", min=0)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    settings = Settings.load()
    source_name = source or settings.source_adapter
    try:
        with closing(_db(data_dir)) as db:
            summary = _sync_and_process_images(
                db,
                settings,
                source_name=source_name,
                enrich=enrich,
                enrich_budget=enrich_budget,
                report_sync=False,
            )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(_sync_message(summary))


@app.command("recall")
def recall(
    query: str,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
    visual_recall: Annotated[bool, typer.Option("--visual")] = False,
    source: Annotated[str | None, typer.Option("--source")] = None,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    """Sync bookmarks once, search the local archive, and exit."""
    settings = Settings.load()
    source_name = source or settings.source_adapter
    try:
        with closing(_db(data_dir)) as db:
            _sync_and_process_images(
                db,
                settings,
                source_name=source_name,
                enrich=False,
                enrich_budget=0,
                report_sync=True,
            )
            service = SearchService(
                db, hybrid_index=_hybrid_if_available(db), visual_index=_visual_if_available(db)
            )
            hits = service.search(
                query,
                limit=limit,
                visual_recall=visual_recall,
            )
            for warning in service.warnings:
                typer.echo(warning, err=True)
            for hit in hits:
                typer.echo(json.dumps(redacted(hit.model_dump(mode="json")), ensure_ascii=False))
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc


@app.command("search")
def search(
    query: str,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
    visual_recall: Annotated[bool, typer.Option("--visual")] = False,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    service = SearchService(
        db,
        hybrid_index=_hybrid_if_available(db),
        visual_index=_visual_if_available(db),
    )
    for hit in service.search(query, limit=limit, visual_recall=visual_recall):
        typer.echo(json.dumps(redacted(hit.model_dump(mode="json")), ensure_ascii=False))
    for warning in service.warnings:
        typer.echo(warning, err=True)
    db.close()


@app.command("map")
def memory_map(
    output: Annotated[Path | None, typer.Option("--output")] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    """Sync once, generate the private interactive 3D bookmark map, and exit."""
    settings = Settings.load()
    source_name = source or settings.source_adapter
    root = data_dir or settings.data_dir
    destination = output or root / "bookmark-memory-map.html"
    try:
        with closing(_db(data_dir)) as db:
            _sync_and_process_images(
                db,
                settings,
                source_name=source_name,
                enrich=False,
                enrich_budget=0,
                report_sync=True,
            )
            result = build_memory_map(db, destination)
    except (
        OptionalFeatureUnavailable,
        ValueError,
        FileNotFoundError,
        OSError,
        RuntimeError,
    ) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc
    if open_browser:
        webbrowser.open(result.path.as_uri())
    typer.echo(
        f"path={result.path} bookmarks={result.bookmarks} "
        f"dimensions={result.dimensions} clusters={result.clusters}"
    )


@app.command("show")
def show(
    tweet_id: str,
    raw: Annotated[
        bool, typer.Option("--raw", help="Private local inspection only; never use for handoff")
    ] = False,
    offset: Annotated[int, typer.Option("--offset", min=0)] = 0,
    max_chars: Annotated[int, typer.Option("--max-chars", min=1, max=32000)] = 8000,
    document_id: Annotated[str | None, typer.Option("--document-id")] = None,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
    evidence: Annotated[
        bool, typer.Option("--evidence", help="Show compact source and media provenance.")
    ] = False,
    thread: Annotated[
        bool,
        typer.Option(
            "--thread/--no-thread",
            help="Include bounded original-author replies (cached for 24 hours).",
        ),
    ] = True,
    refresh_thread: Annotated[bool, typer.Option("--refresh-thread")] = False,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use archived/cached evidence only.")
    ] = False,
) -> None:
    with closing(_db(data_dir)) as db:
        detail = db.get_bookmark(tweet_id)
        if detail is None:
            raise typer.Exit(code=1)
        thread_result = None
        if thread:
            thread_result = inspect_author_thread(
                db, detail, Settings.load(), refresh=refresh_thread, offline=offline
            )
        if raw:
            output = detail
        elif evidence:
            output = db.get_bookmark_evidence(tweet_id) or {}
            text = str(redacted(output.get("text", "")))
            output["text"] = text[offset : offset + max_chars]
            output["offset"] = offset
            output["next_offset"] = offset + len(output["text"])
            output["has_more"] = output["next_offset"] < len(text)
            output["offset_basis"] = "sanitized_text"
            for key in ("links", "media", "documents"):
                items = output.get(key, [])
                output[f"{key}_has_more"] = len(items) > 100
                output[key] = items[:100]
        else:
            output = db.evidence(
                tweet_id, offset=offset, max_chars=max_chars, document_id=document_id
            )
        if thread_result is not None:
            output["author_thread"] = (
                thread_result
                if raw
                else bounded_thread_evidence(thread_result, offset=offset, max_chars=max_chars)
            )
        typer.echo(
            json.dumps(
                output if raw else redacted(output), ensure_ascii=False, default=str, indent=2
            )
        )


def _hybrid(db: ArchiveDB) -> LanceHybridIndex:
    settings = Settings.load()
    return LanceHybridIndex(db.path.parent / "lancedb", FastEmbedProvider(settings.embedding_model))


def _hybrid_if_available(db: ArchiveDB) -> LanceHybridIndex | None:
    if os.getenv("XBOOKMARK_TEXT_SEARCH_ONLY") == "1":
        return None
    if find_spec("lancedb") is None or find_spec("fastembed") is None:
        return None
    return _hybrid(db)


def _visual(db: ArchiveDB) -> LanceVisualIndex:
    return LanceVisualIndex(
        db.path.parent / "lancedb", Siglip2VisualProvider(), current_media=db.current_visual
    )


def _visual_if_available(db: ArchiveDB) -> LanceVisualIndex | None:
    if os.getenv("XBOOKMARK_TEXT_SEARCH_ONLY") == "1":
        return None
    if any(find_spec(module) is None for module in ("lancedb", "transformers", "torch", "PIL")):
        return None
    return _visual(db)


@app.command("reindex")
def reindex(
    full: Annotated[bool, typer.Option("--full")] = False,
    budget: Annotated[int, typer.Option("--budget", min=1)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        count = ReindexService(db, _hybrid(db)).run(full=full, max_documents=budget)
    except (OptionalFeatureUnavailable, ValueError, RuntimeError) as exc:
        typer.echo(safe_error(exc), err=True)
        db.close()
        raise typer.Exit(code=2) from exc
    typer.echo(f"indexed={count}")
    db.close()


@app.command("related")
def related(
    tweet_id: str,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
    visual_recall: Annotated[bool, typer.Option("--visual")] = False,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    detail = db.get_bookmark(tweet_id)
    if detail is None:
        typer.echo(f"bookmark not found: {tweet_id}", err=True)
        db.close()
        raise typer.Exit(code=1)
    index = _hybrid(db)
    try:
        # Force dependency/model loading before returning an empty result from a missing index.
        index.embeddings.query_embed("dependency check")
    except OptionalFeatureUnavailable as exc:
        typer.echo(safe_error(exc), err=True)
        db.close()
        raise typer.Exit(code=2) from exc
    if not index.is_available():
        typer.echo("semantic index is not built; run xbookmark reindex", err=True)
        db.close()
        raise typer.Exit(code=2)
    service = SearchService(db, hybrid_index=index, visual_index=_visual_if_available(db))
    for hit in service.related(tweet_id, limit=limit, visual_recall=visual_recall):
        typer.echo(json.dumps(redacted(hit.model_dump(mode="json")), ensure_ascii=False))
    db.close()


@app.command("hydrate-articles")
def hydrate_articles_command(
    tweet_ids: Annotated[list[str], typer.Option("--tweet-id")],
    budget: Annotated[int, typer.Option("--budget", min=1, max=10)] = 10,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    """Explicit selected X Article hydration; never a collection sync/backfill."""
    settings = Settings.load()
    try:
        with closing(_db(data_dir)) as db:
            source = _sync_source(settings, "tweetxvault")
            if not isinstance(source, TweetxvaultSource):
                raise ValueError("selected article hydration requires tweetxvault")
            try:
                rows = source.hydrate_articles(tweet_ids, budget=budget)
            except (ValueError, RuntimeError, OSError):
                with db.connection:
                    db.record_article_refresh_attempts(source.article_refresh_outcomes)
                raise
            with db.connection:
                for row in rows:
                    db.upsert_source_bookmark(row, commit=False)
                db.record_article_refresh_attempts(source.article_refresh_outcomes)
            present = {row.tweet_id for row in rows}
            typer.echo(
                json.dumps(
                    {
                        "requested": tweet_ids,
                        "import_scope": "local export; refresh attempt reported separately",
                        "refresh_outcomes": source.article_refresh_outcomes,
                        "freshly_refreshed": sorted(
                            item
                            for item, outcome in source.article_refresh_outcomes.items()
                            if outcome["status"] == "refreshed"
                        ),
                        "cached_or_unknown": sorted(
                            item
                            for item, outcome in source.article_refresh_outcomes.items()
                            if outcome["status"] != "refreshed"
                        ),
                        "imported": sorted(present),
                        "not_returned": sorted(set(tweet_ids) - present),
                        "agent_read_status": "not_opened",
                        "remote_coverage": "unknown",
                    }
                )
            )
    except (ValueError, RuntimeError, OSError) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc


@app.command("enrich")
def enrich(
    tweet_ids: Annotated[list[str] | None, typer.Option("--tweet-id")] = None,
    retry_failed: Annotated[bool, typer.Option("--retry-failed")] = False,
    refresh_links: Annotated[bool, typer.Option("--refresh-links")] = False,
    budget: Annotated[int, typer.Option("--budget", min=0)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    coordinator = build_enrichment_coordinator(db, Settings.load())
    if not tweet_ids:
        typer.echo(
            "Select one or more --tweet-id values; whole-archive enrichment is not implicit",
            err=True,
        )
        raise typer.Exit(code=2)
    queued = coordinator.enqueue_all(tweet_ids, refresh_links=refresh_links)
    if retry_failed:
        coordinator.queue.retry_failed(tweet_ids)
    summary = coordinator.process(budget=budget, tweet_ids=tweet_ids)
    typer.echo(
        f"queued={queued} claimed={summary.claimed} completed={summary.completed} "
        f"failed={summary.failed}"
    )
    db.close()


@app.command("process-images")
def process_images(
    budget: Annotated[int, typer.Option("--budget", min=0)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    """Process archived static images once in the foreground and exit."""
    with closing(_db(data_dir)) as db:
        summary = build_enrichment_coordinator(db, Settings.load()).process_static_images(
            budget=budget,
            visual_index=_visual(db),
            document_index=_hybrid_if_available(db),
        )
    typer.echo(_static_image_message(summary))
    for error in summary.errors:
        typer.echo(error, err=True)


@app.command("benchmark-visual")
def benchmark_visual(
    anchors: Path,
    report: Annotated[Path, typer.Option("--report")],
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    """Evaluate private visual-recall anchors without syncing or changing the archive."""
    try:
        with closing(_db(data_dir)) as db:
            visual_index = _visual_if_available(db)
            if visual_index is None or not visual_index.is_available():
                raise OptionalFeatureUnavailable("visual benchmark", extra="search")
            service = SearchService(
                db,
                hybrid_index=_hybrid_if_available(db),
                visual_index=visual_index,
            )
            result = run_visual_benchmark(
                load_visual_anchors(anchors),
                lambda query, limit: service.search(
                    query,
                    limit=limit,
                    visual_recall=True,
                ),
            )
    except (OSError, ValueError, OptionalFeatureUnavailable) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    summary = result["summary"]
    typer.echo(
        f"visual benchmark: anchors={summary['anchors']} passed={summary['passed']} "
        f"pass_rate={summary['pass_rate']:.0%} duplicates={summary['duplicate_results']} "
        f"report={report}"
    )
    if not summary["accepted"]:
        raise typer.Exit(code=1)


@export_app.command("jsonl")
def export_jsonl_command(
    path: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        result = export_jsonl(db, path)
    finally:
        db.close()
    typer.echo(str(result))


@export_app.command("markdown")
def export_markdown_command(
    path: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        result = export_markdown(db, path)
    finally:
        db.close()
    typer.echo(str(result))


@app.command("backup")
def backup_command(
    path: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
    include_secrets: Annotated[bool, typer.Option("--include-secrets")] = False,
) -> None:
    settings = Settings.load()
    root = data_dir or settings.data_dir
    paths = ArchivePaths(
        data_dir=root,
        config_path=Path(
            os.getenv("XBOOKMARK_CONFIG_PATH", str(ArchivePaths.defaults().config_path))
        ),
    )
    manifest = create_backup(paths, path, include_secrets=include_secrets)
    typer.echo(f"files={len(manifest.files)} path={path}")


@app.command("restore")
def restore_command(
    path: Path,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    settings = Settings.load()
    destination = data_dir or settings.data_dir
    try:
        restore_backup(path, destination)
    except (ValueError, OSError) as exc:
        typer.echo(safe_error(exc), err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(str(destination))


@app.command("doctor")
def doctor_command(
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    settings = Settings.load()
    if data_dir is not None:
        settings = settings.model_copy(update={"data_dir": data_dir})
    results = Doctor(settings).run()
    for result in results:
        typer.echo(f"{result.status}	{result.name}	{result.message}")
    if any(result.status == "error" for result in results):
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
