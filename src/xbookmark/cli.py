from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource
from xbookmark.search.service import SearchService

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


if __name__ == "__main__":
    app()
