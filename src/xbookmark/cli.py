from __future__ import annotations

import json
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.ingest.scrollmark import ScrollmarkSource
from xbookmark.ingest.tweetxvault import TweetxvaultSource
from xbookmark.ingest.official_api import OfficialXAPISource
from xbookmark.ingest.sync import SyncService
from xbookmark.index.embeddings import FastEmbedProvider, OptionalFeatureUnavailable
from xbookmark.index.hybrid import LanceHybridIndex
from xbookmark.index.reindex import ReindexService
from xbookmark.search.service import SearchService
from xbookmark.mcp.server import create_mcp_server
from xbookmark.mcp.tools import BookmarkTools
from xbookmark.enrich.coordinator import build_enrichment_coordinator
from xbookmark.doctor import Doctor
from xbookmark.export.backup import create_backup, restore_backup
from xbookmark.export.jsonl import export_jsonl
from xbookmark.export.markdown import export_markdown
from xbookmark.paths import ArchivePaths

app = typer.Typer(no_args_is_help=True)
import_app = typer.Typer(no_args_is_help=True)
export_app = typer.Typer(no_args_is_help=True)
app.add_typer(import_app, name="import")
app.add_typer(export_app, name="export")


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


def _sync_source(settings: Settings, source_name: str):
    if source_name == "tweetxvault":
        if settings.tweetxvault_export_path is not None:
            return TweetxvaultSource(export_path=settings.tweetxvault_export_path)
        return TweetxvaultSource(executable=settings.tweetxvault_executable)
    if source_name == "official_api":
        if not settings.x_api_user_id or not settings.x_api_access_token:
            raise ValueError(
                "official_api requires XBOOKMARK_X_API_USER_ID and "
                "XBOOKMARK_X_API_ACCESS_TOKEN"
            )
        return OfficialXAPISource(
            user_id=settings.x_api_user_id,
            access_token=settings.x_api_access_token,
        )
    raise ValueError(f"unsupported sync source: {source_name}")


@app.command("sync")
def sync(
    source: Annotated[str | None, typer.Option("--source")] = None,
    enrich: Annotated[bool, typer.Option("--enrich/--no-enrich")] = True,
    enrich_budget: Annotated[int, typer.Option("--enrich-budget", min=0)] = 100,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    settings = Settings.load()
    source_name = source or settings.source_adapter
    db = _db(data_dir)
    try:
        adapter = _sync_source(settings, source_name)
        summary = SyncService(
            db, db.path.parent, settings=settings.model_copy(update={"data_dir": db.path.parent})
        ).run(
            adapter,
            source_name=source_name,
            enrich=enrich,
            enrich_budget=enrich_budget,
        )
    except (ValueError, FileNotFoundError) as exc:
        typer.echo(str(exc), err=True)
        db.close()
        raise typer.Exit(code=2) from exc
    if summary.already_running:
        typer.echo("already running")
    else:
        typer.echo(
            f"inserted={summary.inserted} updated={summary.updated} queued={summary.queued} "
            f"enriched={summary.enriched} failed={summary.failed_enrichment}"
        )
    db.close()


@app.command("search")
def search(
    query: str,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    for hit in SearchService(db, hybrid_index=_hybrid_if_available(db)).search(
        query, limit=limit
    ):
        typer.echo(json.dumps(hit.model_dump(mode="json"), ensure_ascii=False))
    db.close()


@app.command("show")
def show(
    tweet_id: str,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    detail = db.get_bookmark(tweet_id)
    if detail is None:
        db.close()
        raise typer.Exit(code=1)
    typer.echo(json.dumps(detail, ensure_ascii=False, default=str, indent=2))
    db.close()


def _hybrid(db: ArchiveDB) -> LanceHybridIndex:
    settings = Settings.load()
    return LanceHybridIndex(db.path.parent / "lancedb", FastEmbedProvider(settings.embedding_model))


def _hybrid_if_available(db: ArchiveDB) -> LanceHybridIndex | None:
    if find_spec("lancedb") is None or find_spec("fastembed") is None:
        return None
    return _hybrid(db)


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
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    index = _hybrid(db)
    try:
        # Force dependency/model loading before returning an empty result from a missing index.
        index.embeddings.query_embed("dependency check")
    except OptionalFeatureUnavailable as exc:
        typer.echo(str(exc), err=True)
        db.close()
        raise typer.Exit(code=2) from exc
    for hit in SearchService(db, hybrid_index=index).related(tweet_id, limit=limit):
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
        f"queued={queued} claimed={summary.claimed} completed={summary.completed} failed={summary.failed}"
    )
    db.close()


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


@app.command("mcp")
def mcp_server(
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        server = create_mcp_server(BookmarkTools(db, hybrid_index=_hybrid_if_available(db)))
    except OptionalFeatureUnavailable as exc:
        # MCP itself is optional. A missing semantic index does not prevent MCP startup,
        # but a missing MCP SDK does.
        if exc.feature != "MCP server":
            try:
                server = create_mcp_server(BookmarkTools(db))
            except OptionalFeatureUnavailable as mcp_exc:
                typer.echo(str(mcp_exc), err=True)
                db.close()
                raise typer.Exit(code=2) from mcp_exc
        else:
            typer.echo(str(exc), err=True)
            db.close()
            raise typer.Exit(code=2) from exc
    try:
        server.run()
    finally:
        db.close()


if __name__ == "__main__":
    app()
