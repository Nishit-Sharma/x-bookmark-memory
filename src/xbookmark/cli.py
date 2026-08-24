from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.index.embeddings import FastEmbedProvider, OptionalFeatureUnavailable
from xbookmark.index.hybrid import LanceHybridIndex
from xbookmark.index.reindex import ReindexService
from xbookmark.search.service import SearchService
from xbookmark.mcp.server import create_mcp_server
from xbookmark.mcp.tools import BookmarkTools
from xbookmark.enrich.coordinator import build_enrichment_coordinator

app = typer.Typer(no_args_is_help=True)
import_app = typer.Typer(no_args_is_help=True)
app.add_typer(import_app, name="import")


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


@app.command("search")
def search(
    query: str,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    for hit in SearchService(db).search(query, limit=limit):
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


@app.command("mcp")
def mcp_server(
    data_dir: Annotated[Path | None, typer.Option("--data-dir")] = None,
) -> None:
    db = _db(data_dir)
    try:
        server = create_mcp_server(BookmarkTools(db, hybrid_index=_hybrid(db)))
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
