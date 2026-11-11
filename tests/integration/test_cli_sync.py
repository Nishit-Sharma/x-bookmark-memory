import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from xbookmark.cli import app
from xbookmark.db import ArchiveDB
from xbookmark.ingest.sync import SyncSummary
from xbookmark.memory_map import _project
from xbookmark.models import SearchQuery, SourceAuthor, SourceBookmark


def test_sync_uses_tweetxvault_export_and_skips_unchanged_export(
    tmp_path: Path, monkeypatch
) -> None:
    export = tmp_path / "tweetxvault.json"
    export.write_text(
        json.dumps(
            [
                {
                    "tweet_id": "701",
                    "text": "sync me",
                    "author_id": "7",
                    "author_username": "syncer",
                    "author_display_name": "Sync User",
                    "added_at": "2026-08-24T12:00:00Z",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", str(export))

    runner = CliRunner()
    first = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(tmp_path / "data")],
    )
    second = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(tmp_path / "data")],
    )

    assert first.exit_code == 0, first.output
    assert "inserted=1" in first.output
    assert second.exit_code == 0, second.output
    assert "inserted=0" in second.output
    assert "updated=0" in second.output
    db = ArchiveDB.open(tmp_path / "data" / "archive.sqlite3")
    assert db.count("bookmarks") == 1
    db.close()


def test_import_scrollmark_command(tmp_path: Path, fixture_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["import", "scrollmark", str(fixture_dir / "scrollmark.json"), "--data-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "inserted=1" in result.output


def test_recall_syncs_before_searching_and_exits(tmp_path: Path, monkeypatch) -> None:
    export = tmp_path / "tweetxvault.json"
    export.write_text(
        json.dumps(
            [
                {
                    "tweet_id": "702",
                    "text": "design system inspiration",
                    "author_id": "7",
                    "author_username": "designer",
                    "author_display_name": "Design User",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", str(export))

    result = CliRunner().invoke(
        app,
        ["recall", "design system", "--data-dir", str(tmp_path / "data")],
    )

    assert result.exit_code == 0, result.output
    assert "sync: inserted=1" in result.output
    assert '"tweet_id": "702"' in result.output


def test_tweetxvault_latest_uses_collection_sort_index_and_migrates_existing_rows(
    tmp_path: Path, monkeypatch
) -> None:
    export = tmp_path / "tweetxvault.json"
    rows = [
        {
            "tweet_id": "older",
            "text": "older bookmark",
            "author_id": "7",
            "author_username": "designer",
            "collection": {"sort_index": "100"},
        },
        {
            "tweet_id": "newer",
            "text": "newer bookmark",
            "author_id": "7",
            "author_username": "designer",
            "collection": {"sort_index": "200"},
        },
    ]
    export.write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_EXPORT_PATH", str(export))
    data_dir = tmp_path / "data"
    runner = CliRunner()

    first = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(data_dir)],
    )
    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    db.connection.execute("UPDATE bookmarks SET source_revision = NULL")
    db.connection.execute("UPDATE source_checkpoints SET cursor_value = substr(cursor_value, 3)")
    db.connection.commit()
    db.close()
    second = runner.invoke(
        app,
        ["sync", "--source", "tweetxvault", "--no-enrich", "--data-dir", str(data_dir)],
    )

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert "updated=2" in second.output
    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    assert [hit.tweet_id for hit in db.search(SearchQuery(), limit=2)] == ["newer", "older"]
    db.close()


def test_map_syncs_builds_private_html_opens_and_exits(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    author = SourceAuthor(author_id="7", username="designer", display_name="Design User")
    for index in range(5):
        db.upsert_source_bookmark(
            SourceBookmark(
                tweet_id=str(800 + index),
                canonical_url=f"https://x.com/designer/status/{800 + index}",
                text=(
                    "holographic </script><script>alert(1)</script> interface"
                    if index == 0
                    else f"semantic design cluster {index}"
                ),
                author=author,
                raw_payload={"private_secret": "must-not-leak"},
                source_adapter="test",
                source_revision=str(100 + index),
            )
        )
    db.close()
    vectors = np.asarray(
        [
            [1.0, 0.0, 0.0, 0.1],
            [0.9, 0.1, 0.0, 0.2],
            [0.0, 1.0, 0.0, 0.3],
            [0.0, 0.1, 1.0, 0.4],
            [-0.8, 0.2, 0.1, 0.5],
        ],
        dtype=np.float32,
    )
    monkeypatch.setattr(
        "xbookmark.memory_map._tweet_vectors",
        lambda _index_dir: ([str(800 + index) for index in range(5)], vectors, 4),
    )
    from types import SimpleNamespace

    db = ArchiveDB.open(data_dir / "archive.sqlite3")
    for media_id, parent_id in (("image-a", "800"), ("image-b", "800"), ("image-c", "801")):
        # Preserve the existing post while adding independent media fixtures.
        db.connection.execute(
            "INSERT INTO media(media_id,tweet_id,source_url,media_type,updated_at) "
            "VALUES(?,?,?,?,?)",
            (media_id, parent_id, "https://example.com/" + media_id, "photo", "fixture"),
        )
        db.store_media_asset(
            media_id, SimpleNamespace(relative_path=media_id + ".png", sha256="fixturehash")
        )
    db.close()
    visual_rows = [
        {
            "media_id": "image-a",
            "source_hash": "fixturehash",
            "parent_tweet_id": "800",
            "text_model_id": "google/siglip2-base-patch16-224",
            "image_model_id": "google/siglip2-base-patch16-224",
            "dimension": 768,
            "vector": [2.0] + [0.0] * 767,
        },
        {
            "media_id": "image-b",
            "source_hash": "fixturehash",
            "parent_tweet_id": "800",
            "text_model_id": "google/siglip2-base-patch16-224",
            "image_model_id": "google/siglip2-base-patch16-224",
            "dimension": 768,
            "vector": [0.0, 1.0] + [0.0] * 766,
        },
        {
            "media_id": "image-c",
            "source_hash": "fixturehash",
            "parent_tweet_id": "801",
            "text_model_id": "google/siglip2-base-patch16-224",
            "image_model_id": "google/siglip2-base-patch16-224",
            "dimension": 768,
            "vector": [0.0, 0.0, 1.0] + [0.0] * 765,
        },
    ]

    class FixtureVisualProvider:
        text_model_id = "google/siglip2-base-patch16-224"
        image_model_id = "google/siglip2-base-patch16-224"
        dimension = 768

        def query_embed(self, text: str) -> list[float]:
            return [float(len(text))] + [1.0] * 767

    monkeypatch.setattr("xbookmark.memory_map.Siglip2VisualProvider", FixtureVisualProvider)
    monkeypatch.setattr(
        "xbookmark.memory_map.LanceVisualIndex.image_vectors", lambda _index: visual_rows
    )
    projected: list[np.ndarray] = []

    def capture_project(np_module, values):
        projected.append(values.copy())
        return _project(np_module, values)

    monkeypatch.setattr("xbookmark.memory_map._project", capture_project)
    monkeypatch.setattr("xbookmark.cli._run_sync", lambda *_args, **_kwargs: SyncSummary(updated=1))
    opened: list[str] = []
    monkeypatch.setattr("xbookmark.cli.webbrowser.open", opened.append)
    output = tmp_path / "bookmark-map.html"

    result = CliRunner().invoke(
        app,
        ["map", "--output", str(output), "--data-dir", str(data_dir)],
    )

    assert result.exit_code == 0, result.output
    assert "sync: inserted=0 updated=1" in result.output
    assert "bookmarks=5 dimensions=772 clusters=3" in result.output
    assert opened == [output.resolve().as_uri()]
    document = output.read_text(encoding="utf-8")
    assert "three@0.180.0" in document
    assert '<span id="status-dimensions"></span>D → 3D projection' in document
    assert 'document.getElementById("status-dimensions").textContent=data.dimensions' in document
    assert "384D → 3D projection" not in document
    assert 'document.documentElement.dataset.renderReady="true"' in document
    assert "must-not-leak" not in document
    encoded = document.split('<script id="bookmark-data" type="application/json">', 1)[1]
    encoded = encoded.split("</script>", 1)[0]
    payload = json.loads(encoded)
    assert len(payload["bookmarks"]) == 5
    assert payload["bookmarks"][0]["visual_media_id"] == "image-a"
    assert payload["bookmarks"][1]["visual_media_id"] == "image-c"
    assert all(item["visual_media_id"] is None for item in payload["bookmarks"][2:])
    assert np.linalg.norm(projected[0][0, :4]) == pytest.approx(0.4**0.5)
    assert projected[0][0, 4] == pytest.approx(0.6**0.5 * 2 / 5**0.5)
    assert projected[0][0, 5] == pytest.approx(0.6**0.5 / 5**0.5)
    assert np.linalg.norm(projected[0][2, 4:]) == pytest.approx(0.6**0.5)
    assert all(len(item["neighbors"]) == 4 for item in payload["bookmarks"])
    assert all(index not in item["neighbors"] for index, item in enumerate(payload["bookmarks"]))
    radii = [sum(value**2 for value in item["position"]) ** 0.5 for item in payload["bookmarks"]]
    assert max(radii) <= 2.21
