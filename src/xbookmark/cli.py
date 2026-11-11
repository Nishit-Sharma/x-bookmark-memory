from __future__ import annotations

import json
import webbrowser
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer

from xbookmark.author_threads import inspect_author_thread
from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.doctor import Doctor
from xbookmark.enrich.coordinator import (
    StaticImageProcessingSummary,
    build_enrichment_coordinator,
)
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

app = typer.Typer(no_args_is_help=True)
import_app = typer.Typer(no_args_is_help=True)
export_app = typer.Typer(no_args_is_help=True)
app.add_typer(import_app, name="import")
app.add_typer(export_app, name="export")

_FOREGROUND_IMAGE_BUDGET = 100


def _db(data_dir: Path | None = None) -> ArchiveDB:
    settings = Settings.load()
    root = data_dir or settings.data_dir
    root.mkdir(parents=True, exist_ok=True)
    return ArchiveDB.open(root / "archive.sqlite3")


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
    if not summary.already_running and (index := _hybrid_if_available(db)) is not None:
        ReindexService(db, index).run()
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
        typer.echo(f"images: visual_coverage=incomplete error={exc}", err=True)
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
    _run_foreground_images(db, settings)
    return summary


@app.command("sync")
def sync(
    source: Annotated[str | None, typer.Option("--source")] = None,
    enrich: Annotated[bool, typer.Option("--enrich/--no-enrich")] = True,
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
        typer.echo(str(exc), err=True)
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
            hits = SearchService(
                db,
                hybrid_index=_hybrid_if_available(db),
                visual_index=_visual_if_available(db),
            ).search(
                query,
                limit=limit,
                visual_recall=visual_recall,
            )
            for hit in hits:
                typer.echo(json.dumps(hit.model_dump(mode="json"), ensure_ascii=False))
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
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
        typer.echo(json.dumps(hit.model_dump(mode="json"), ensure_ascii=False))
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
        typer.echo(str(exc), err=True)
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
        detail = db.get_bookmark_evidence(tweet_id) if evidence else db.get_bookmark(tweet_id)
        if detail is None:
            raise typer.Exit(code=1)
        if thread:
            detail["author_thread"] = inspect_author_thread(
                db, detail, Settings.load(), refresh=refresh_thread, offline=offline
            )
        typer.echo(json.dumps(detail, ensure_ascii=False, default=str, indent=2))


def _hybrid(db: ArchiveDB) -> LanceHybridIndex:
    settings = Settings.load()
    return LanceHybridIndex(db.path.parent / "lancedb", FastEmbedProvider(settings.embedding_model))


def _hybrid_if_available(db: ArchiveDB) -> LanceHybridIndex | None:
    if find_spec("lancedb") is None or find_spec("fastembed") is None:
        return None
    return _hybrid(db)


def _visual(db: ArchiveDB) -> LanceVisualIndex:
    return LanceVisualIndex(db.path.parent / "lancedb", Siglip2VisualProvider())


def _visual_if_available(db: ArchiveDB) -> LanceVisualIndex | None:
    if any(find_spec(module) is None for module in ("lancedb", "transformers", "torch", "PIL")):
        return None
    return _visual(db)


@app.command("reindex")
def reindex(
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        count = ReindexService(db, _hybrid(db)).run()
    except OptionalFeatureUnavailable as exc:
        typer.echo(str(exc), err=True)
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
        typer.echo(str(exc), err=True)
        db.close()
        raise typer.Exit(code=2) from exc
    if not index.is_available():
        typer.echo("semantic index is not built; run xbookmark reindex", err=True)
        db.close()
        raise typer.Exit(code=2)
    service = SearchService(db, hybrid_index=index, visual_index=_visual_if_available(db))
    for hit in service.related(tweet_id, limit=limit, visual_recall=visual_recall):
        typer.echo(json.dumps(hit.model_dump(mode="json"), ensure_ascii=False))
    db.close()


@app.command("enrich")
def enrich(
    budget: Annotated[int, typer.Option("--budget", min=0)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    coordinator = build_enrichment_coordinator(db, Settings.load())
    queued = coordinator.enqueue_all()
    summary = coordinator.process(budget=budget)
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
        typer.echo(str(exc), err=True)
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
    paths = ArchivePaths(data_dir=root, config_path=ArchivePaths.defaults().config_path)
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
        typer.echo(str(exc), err=True)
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
