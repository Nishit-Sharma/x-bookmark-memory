import builtins
from pathlib import Path

from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource

runner = CliRunner()


def _seed(data_dir: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    for bookmark in XArchiveSource(fixture_dir / "xarchive.json").iter_bookmarks(None):
        db.upsert_source_bookmark(bookmark)
    db.close()


def _hide_fastembed(monkeypatch) -> None:
    original_import = builtins.__import__

    def missing_fastembed(name: str, *args, **kwargs):
        if name == "fastembed":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_fastembed)


def test_reindex_explains_missing_search_extra(
    tmp_path: Path, fixture_dir: Path, monkeypatch
) -> None:
    _seed(tmp_path, fixture_dir)
    _hide_fastembed(monkeypatch)

    result = runner.invoke(app, ["reindex", "--data-dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "semantic search is unavailable" in result.output


def test_related_explains_missing_search_extra(
    tmp_path: Path, fixture_dir: Path, monkeypatch
) -> None:
    _seed(tmp_path, fixture_dir)
    _hide_fastembed(monkeypatch)

    result = runner.invoke(app, ["related", "1001", "--data-dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "semantic search is unavailable" in result.output


def test_hybrid_if_available_returns_none_when_search_extra_is_missing(
    tmp_path: Path, monkeypatch
) -> None:
    import xbookmark.cli as cli

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    monkeypatch.setattr(cli, "find_spec", lambda name: None)
    monkeypatch.setattr(cli, "_hybrid", lambda _db: (_ for _ in ()).throw(AssertionError("called")))

    assert cli._hybrid_if_available(db) is None
    db.close()


def test_search_cli_uses_hybrid_backend_when_available(
    tmp_path: Path, fixture_dir: Path, monkeypatch
) -> None:
    import xbookmark.cli as cli
    from xbookmark.models import IndexHit

    class FakeHybrid:
        def search(self, query, limit):
            if "long term context" not in query.text:
                return []
            return [
                IndexHit(
                    document_id="tweet:1001",
                    parent_tweet_id="1001",
                    kind="tweet",
                    text="semantic match",
                    dense_rank=1,
                    fused_score=0.9,
                )
            ]

    _seed(tmp_path, fixture_dir)
    monkeypatch.setattr(cli, "_hybrid_if_available", lambda db: FakeHybrid())

    result = runner.invoke(
        app,
        ["search", "long term context for autonomous software", "--data-dir", str(tmp_path)],
    )

    assert result.exit_code == 0
    assert '"tweet_id": "1001"' in result.output
    assert '"dense_rank": 1' in result.output


def test_search_cli_visual_mode_doubles_visual_weight(
    tmp_path: Path, fixture_dir: Path, monkeypatch
) -> None:
    import xbookmark.cli as cli
    from xbookmark.models import IndexHit

    class FakeHybrid:
        def search(self, query, limit):
            return [IndexHit(document_id="tweet:1001", parent_tweet_id="1001", dense_rank=1)]

    class FakeVisual:
        def search(self, query, limit):
            return [
                IndexHit(
                    document_id="visual:m1",
                    parent_tweet_id="1002",
                    matched_modalities=("visual",),
                    matched_media_id="m1",
                    content_hash="fixturehash",
                    visual_rank=1,
                )
            ]

        def related(self, parent_tweet_id, limit):
            return []

    _seed(tmp_path, fixture_dir)
    from types import SimpleNamespace

    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.store_media_asset("m1", SimpleNamespace(relative_path="fixture.png", sha256="fixturehash"))
    db.close()
    monkeypatch.setattr(cli, "_hybrid_if_available", lambda db: FakeHybrid())
    monkeypatch.setattr(cli, "_visual_if_available", lambda db: FakeVisual())

    result = runner.invoke(
        app,
        ["search", "abstract layout", "--visual", "--data-dir", str(tmp_path)],
    )

    assert result.exit_code == 0
    assert result.output.splitlines()[0].startswith('{"tweet_id": "1002"')
