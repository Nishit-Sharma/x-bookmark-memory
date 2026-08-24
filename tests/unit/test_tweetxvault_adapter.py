import json
from pathlib import Path

from xbookmark.ingest.tweetxvault import TweetxvaultSource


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
                    "height": 800
                }
            ],
            "urls": [
                {
                    "url": "https://t.co/abc",
                    "expanded_url": "https://example.com/post",
                    "display_url": "example.com/post",
                    "resolved": {"canonical_url": "https://example.com/post"}
                }
            ],
            "unknown_export_field": "kept"
        }
    ]


def test_tweetxvault_reads_current_json_export_and_local_media(tmp_path: Path) -> None:
    media = tmp_path / "photo.jpg"
    media.write_bytes(b"photo")
    export = tmp_path / "bookmarks.json"
    export.write_text(json.dumps(_payload(str(media))), encoding="utf-8")

    row = list(TweetxvaultSource(export_path=export).iter_bookmarks(None))[0]

    assert row.tweet_id == "7001"
    assert row.author.username == "agentbuilder"
    assert row.bookmarked_at is not None
    assert row.media[0].local_source_path == str(media)
    assert row.links[0].url == "https://example.com/post"
    assert row.raw_payload["unknown_export_field"] == "kept"
    assert row.source_adapter == "tweetxvault"


def test_tweetxvault_executable_uses_argument_list_and_out_file(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args, *, check, capture_output, text):
        calls.append(list(args))
        out = Path(args[args.index("--out") + 1])
        out.write_text(json.dumps(_payload()), encoding="utf-8")
        class Result:
            stdout = ""
        return Result()

    monkeypatch.setattr("xbookmark.ingest.tweetxvault.subprocess.run", fake_run)
    source = TweetxvaultSource(executable="tweetxvault")

    rows = list(source.iter_bookmarks(None))

    assert rows[0].tweet_id == "7001"
    assert calls == [["tweetxvault", "export", "json", "--collection", "bookmarks", "--out", calls[0][-1]]]
