from pathlib import Path

from xbookmark.ingest.scrollmark import ScrollmarkSource


def test_scrollmark_normalizes_and_preserves_unknown_fields(fixture_dir: Path) -> None:
    source = ScrollmarkSource(fixture_dir / "scrollmark.json")

    rows = list(source.iter_bookmarks(None))

    assert len(rows) == 1
    row = rows[0]
    assert row.tweet_id == "9001"
    assert row.author.username == "memorydev"
    assert row.collections == ("Agents",)
    assert row.links[0].url == "https://example.com/memory"
    assert row.media[0].source_url.endswith("example.jpg")
    assert row.raw_payload["scrollmark_only_field"] == {"preserve": True}
    assert row.source_adapter == "scrollmark"
