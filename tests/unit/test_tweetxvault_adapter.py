import json
import subprocess
from pathlib import Path

import pytest

from xbookmark.ingest.tweetxvault import TweetxvaultSource, normalize_tweetxvault_record


def _payload(local_media: str | None = None) -> list[dict[str, object]]:
    return [
        {
            "tweet_id": "7001",
            "text": "Persistent agents need durable state",
            "author_id": "77",
            "author_username": "agentbuilder",
            "author_display_name": "Agent Builder",
            "created_at": "Sat Mar 14 00:00:00 +0000 2026",
            "added_at": "2026-08-22T10:00:00Z",
            "conversation_id": "7000",
            "lang": "en",
            "media": [
                {
                    "media_key": "3_7001",
                    "media_type": "photo",
                    "media_url": "https://pbs.twimg.com/media/a.jpg",
                    "local_path": local_media,
                    "width": 1200,
                    "height": 800,
                }
            ],
            "urls": [
                {
                    "url": "https://t.co/abc",
                    "expanded_url": "https://example.com/post",
                    "display_url": "example.com/post",
                    "resolved": {"canonical_url": "https://example.com/post"},
                }
            ],
            "unknown_export_field": "kept",
        }
    ]


def test_tweetxvault_reads_current_json_export_and_local_media(tmp_path: Path) -> None:
    media = tmp_path / "photo.jpg"
    media.write_bytes(b"photo")
    export = tmp_path / "bookmarks.json"
    export.write_text(json.dumps(_payload(str(media))), encoding="utf-8")

    row = list(TweetxvaultSource(export_path=export, media_base_dir=tmp_path).iter_bookmarks(None))[
        0
    ]

    assert row.tweet_id == "7001"
    assert row.author.username == "agentbuilder"
    assert row.bookmarked_at is not None
    assert row.media[0].local_source_path == str(media)
    assert row.links[0].url == "https://example.com/post"
    assert row.raw_payload["unknown_export_field"] == "kept"
    assert row.source_adapter == "tweetxvault"


def test_tweetxvault_executable_syncs_bookmarks_before_export(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args, *, check, capture_output, text, timeout):
        calls.append(list(args))
        if "--out" in args:
            out = Path(args[args.index("--out") + 1])
            out.write_text(json.dumps(_payload()), encoding="utf-8")

        class Result:
            stdout = ""

        result = Result()
        if "--help" in args:
            result.stdout = "--backfill --limit --skip-embed"
        return result

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", fake_run)
    source = TweetxvaultSource(executable="tweetxvault")

    rows = list(source.iter_bookmarks(None))

    assert rows[0].tweet_id == "7001"
    assert calls[0] == ["tweetxvault", "sync", "bookmarks", "--help"]
    assert calls[1] == [
        "tweetxvault",
        "sync",
        "bookmarks",
        "--skip-enrich",
        "--skip-embed",
        "--skip-articles",
        "--skip-media",
        "--skip-unfurl",
        "--skip-threads",
        "--backfill",
        "--limit",
        "5",
    ]
    assert calls[2][:-1] == [
        "tweetxvault",
        "export",
        "json",
        "--collection",
        "bookmarks",
        "--out",
    ]
    assert Path(calls[2][-1]).name.startswith("xbookmark-tweetxvault-")


def test_tweetxvault_passes_browser_profile_and_timeout(tmp_path: Path, monkeypatch) -> None:
    calls: list[tuple[list[str], float]] = []

    def fake_run(args, *, check, capture_output, text, timeout):
        calls.append((list(args), timeout))
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_text(json.dumps(_payload()))
        from types import SimpleNamespace

        return SimpleNamespace(stdout="--backfill --limit --skip-embed" if "--help" in args else "")

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", fake_run)
    list(
        TweetxvaultSource(
            executable="tweetxvault-helium",
            browser="helium",
            profile_path=tmp_path / "Default",
            timeout_seconds=42,
        ).iter_bookmarks(None)
    )

    assert calls[1] == (
        [
            "tweetxvault-helium",
            "sync",
            "bookmarks",
            "--skip-enrich",
            "--skip-embed",
            "--skip-articles",
            "--skip-media",
            "--skip-unfurl",
            "--skip-threads",
            "--backfill",
            "--limit",
            "5",
            "--browser",
            "helium",
            "--profile-path",
            str(tmp_path / "Default"),
        ],
        42,
    )


def test_tweetxvault_accepts_current_nested_export_shape(tmp_path: Path) -> None:
    media = tmp_path / "current.jpg"
    media.write_bytes(b"photo")
    export = tmp_path / "current.json"
    export.write_text(
        json.dumps(
            [
                {
                    "tweet_id": "8001",
                    "text": "nested export",
                    "created_at": "Sat Mar 14 00:00:00 +0000 2026",
                    "author": {
                        "id": "88",
                        "username": "nested",
                        "display_name": "Nested User",
                    },
                    "collection": {
                        "type": "bookmark",
                        "added_at": "2026-08-23T10:00:00Z",
                        "sort_index": "1874479423386405446",
                    },
                    "media": [
                        {
                            "media_key": "3_nested",
                            "type": "photo",
                            "url": "https://pbs.twimg.com/media/nested.jpg",
                            "download": {"local_path": str(media), "content_type": "image/jpeg"},
                        }
                    ],
                    "article": {
                        "title": "Long article",
                        "summary_text": "Summary",
                        "content_text": "Deep article body about durable memory queues.",
                    },
                }
            ]
        ),
        encoding="utf-8",
    )

    row = list(TweetxvaultSource(export_path=export, media_base_dir=tmp_path).iter_bookmarks(None))[
        0
    ]

    assert row.author.author_id == "88"
    assert row.author.username == "nested"
    assert row.bookmarked_at is not None
    assert row.source_revision == "1874479423386405446"
    assert row.media[0].local_source_path == str(media)


def test_tweetxvault_preserves_normalized_and_raw_source_alt_text() -> None:
    payload = _payload()[0]
    payload["media"] = [
        {
            "media_key": "3_direct",
            "media_type": "photo",
            "media_url": "https://pbs.twimg.com/media/direct.jpg",
            "alt_text": "  Direct source alt text  ",
        },
        {
            "media_key": "3_raw",
            "media_type": "photo",
            "media_url": "https://pbs.twimg.com/media/raw.jpg",
        },
    ]
    payload["raw_json"] = {
        "legacy": {
            "extended_entities": {
                "media": [{"media_key": "3_raw", "ext_alt_text": "Raw source alt text"}]
            }
        }
    }

    row = normalize_tweetxvault_record(payload)

    assert [media.alt_text for media in row.media] == [
        "Direct source alt text",
        "Raw source alt text",
    ]


def test_tweetxvault_resolves_relative_download_paths_from_its_data_dir(tmp_path: Path) -> None:
    tweetxvault_data = tmp_path / "tweetxvault-data"
    media = tweetxvault_data / "media" / "7001" / "3_7001.jpg"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"photo")
    payload = _payload()
    payload[0]["media"][0]["download"] = {
        "local_path": "media/7001/3_7001.jpg",
        "content_type": "image/jpeg",
    }
    payload[0]["media"][0].pop("local_path", None)
    export = tmp_path / "bookmarks.json"
    export.write_text(json.dumps(payload), encoding="utf-8")

    row = list(
        TweetxvaultSource(
            export_path=export,
            media_base_dir=tweetxvault_data,
        ).iter_bookmarks(None)
    )[0]

    assert row.media[0].local_source_path == str(media)


def test_tweetxvault_rejects_local_media_outside_its_data_dir(tmp_path: Path) -> None:
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"photo")
    data_dir = tmp_path / "tweetxvault-data"
    data_dir.mkdir()
    export = tmp_path / "bookmarks.json"
    export.write_text(json.dumps(_payload(str(outside))), encoding="utf-8")

    row = list(TweetxvaultSource(export_path=export, media_base_dir=data_dir).iter_bookmarks(None))[
        0
    ]

    assert row.media[0].local_source_path is None


def test_tweetxvault_preserves_exact_raw_sync_fields() -> None:
    payload = _payload()[0]
    payload["synced_at"] = "2026-08-25T00:00:00Z"
    payload["collection"] = {
        "type": "bookmark",
        "synced_at": "2026-08-25T00:00:00Z",
    }
    payload["raw_json"] = {
        "views": {"count": "100"},
        "legacy": {"favorite_count": 10, "full_text": "keep me"},
    }

    row = normalize_tweetxvault_record(payload)

    assert row.raw_payload["synced_at"] == "2026-08-25T00:00:00Z"
    assert row.raw_payload["collection"]["synced_at"] == "2026-08-25T00:00:00Z"
    assert row.raw_payload["raw_json"]["views"] == {"count": "100"}
    assert row.raw_payload["raw_json"]["legacy"] == {"favorite_count": 10, "full_text": "keep me"}


def test_tweetxvault_checkpoint_preserves_changed_source_snapshots(tmp_path: Path) -> None:
    export = tmp_path / "bookmarks.json"
    payload = _payload()
    payload[0]["collection"] = {"type": "bookmark", "synced_at": "first"}
    export.write_text(json.dumps(payload), encoding="utf-8")
    first = TweetxvaultSource(export_path=export)
    assert len(list(first.iter_bookmarks(None))) == 1
    checkpoint = first.checkpoint()

    payload[0]["collection"]["synced_at"] = "second"
    export.write_text(json.dumps(payload), encoding="utf-8")
    second = TweetxvaultSource(export_path=export)

    assert len(list(second.iter_bookmarks(checkpoint))) == 1


def test_tweetxvault_failure_gives_auth_recovery_without_command_output(monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise subprocess.CalledProcessError(
            1,
            ["tweetxvault", "sync", "bookmarks"],
            stderr="sensitive cookie details",
        )

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", fail)

    with pytest.raises(RuntimeError, match="authentication not established") as error:
        list(TweetxvaultSource(executable="tweetxvault").iter_bookmarks(None))

    assert "sensitive cookie details" not in str(error.value)
