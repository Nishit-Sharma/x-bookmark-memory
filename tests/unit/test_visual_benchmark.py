import json
from pathlib import Path

import pytest

from xbookmark.models import SearchResult
from xbookmark.visual_benchmark import VisualAnchor, load_visual_anchors, run_visual_benchmark


def _result(tweet_id: str, media_id: str | None = None) -> SearchResult:
    return SearchResult(
        tweet_id=tweet_id,
        canonical_url=f"https://x.com/user/status/{tweet_id}",
        text="",
        author_username="user",
        author_display_name="User",
        matched_modalities=("visual",) if media_id else ("text",),
        matched_media_id=media_id,
        snippet="",
    )


def test_visual_benchmark_requires_coherent_top_five_matches_without_duplicates() -> None:
    anchors = [
        VisualAnchor(
            name=f"anchor-{index}",
            query=f"layout {index}",
            expected_tweet_id=str(index),
            expected_media_id=f"media-{index}",
        )
        for index in range(20)
    ]

    def search(query: str, limit: int) -> list[SearchResult]:
        index = int(query.rsplit(" ", 1)[1])
        if index == 0:
            duplicate = _result("other", "other-media")
            return [duplicate, duplicate]
        if index < 17:
            return [_result(str(index), f"media-{index}")][:limit]
        return [_result(str(index))][:limit]

    report = run_visual_benchmark(anchors, search)

    assert report["summary"] == {
        "anchors": 20,
        "minimum_anchors": 20,
        "passed": 16,
        "pass_rate": 0.8,
        "minimum_pass_rate": 0.8,
        "duplicate_results": 1,
        "accepted": False,
    }
    assert report["anchors"][0]["duplicate_tweet_ids"] == ["other"]
    assert report["anchors"][1]["coherent_visual_match"] is True
    assert report["anchors"][17]["coherent_visual_match"] is False

    def accepted_search(query: str, limit: int) -> list[SearchResult]:
        index = int(query.rsplit(" ", 1)[1])
        media_id = f"media-{index}" if index < 16 else None
        return [_result(str(index), media_id)][:limit]

    accepted = run_visual_benchmark(anchors, accepted_search)
    assert accepted["summary"]["accepted"] is True


def test_visual_anchor_file_rejects_non_string_identifiers(tmp_path: Path) -> None:
    anchors = tmp_path / "anchors.jsonl"
    anchors.write_text(
        json.dumps({"name": "layout", "query": "sidebar", "expected_tweet_id": 123}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="expected_tweet_id must be strings"):
        load_visual_anchors(anchors)
