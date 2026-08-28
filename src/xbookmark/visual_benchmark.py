from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xbookmark.models import SearchResult

TOP_K = 5
MINIMUM_ANCHORS = 20
MINIMUM_PASS_RATE = 0.8


@dataclass(frozen=True)
class VisualAnchor:
    name: str
    query: str
    expected_tweet_id: str
    expected_media_id: str | None = None


def load_visual_anchors(path: Path) -> list[VisualAnchor]:
    anchors: list[VisualAnchor] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError("anchor must be a JSON object")
            name = value["name"]
            query = value["query"]
            expected_tweet_id = value["expected_tweet_id"]
            expected_media_id = value.get("expected_media_id")
            if not all(isinstance(item, str) for item in (name, query, expected_tweet_id)):
                raise TypeError("name, query, and expected_tweet_id must be strings")
            if expected_media_id is not None and not isinstance(expected_media_id, str):
                raise TypeError("expected_media_id must be a string")
            if expected_media_id is not None and not expected_media_id.strip():
                raise TypeError("expected_media_id cannot be empty")
            anchor = VisualAnchor(
                name=name.strip(),
                query=query.strip(),
                expected_tweet_id=expected_tweet_id.strip(),
                expected_media_id=expected_media_id.strip() if expected_media_id else None,
            )
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f"invalid visual anchor on line {line_number}: {exc}") from exc
        if not anchor.name or not anchor.query or not anchor.expected_tweet_id:
            raise ValueError(f"visual anchor fields cannot be empty on line {line_number}")
        anchors.append(anchor)
    if len({anchor.name for anchor in anchors}) != len(anchors):
        raise ValueError("visual anchor names must be unique")
    return anchors


def run_visual_benchmark(
    anchors: list[VisualAnchor],
    search: Callable[[str, int], list[SearchResult]],
) -> dict[str, Any]:
    reviews: list[dict[str, Any]] = []
    passed = 0
    duplicate_results = 0
    for anchor in anchors:
        results = search(anchor.query, TOP_K)
        result_ids = [result.tweet_id for result in results]
        duplicates = sorted(
            tweet_id for tweet_id in set(result_ids) if result_ids.count(tweet_id) > 1
        )
        duplicate_results += len(duplicates)
        match = next(
            (result for result in results if result.tweet_id == anchor.expected_tweet_id),
            None,
        )
        coherent = bool(
            match
            and "visual" in match.matched_modalities
            and match.matched_media_id
            and (
                anchor.expected_media_id is None
                or match.matched_media_id == anchor.expected_media_id
            )
            and not duplicates
        )
        passed += int(coherent)
        reviews.append(
            {
                "name": anchor.name,
                "query": anchor.query,
                "expected_tweet_id": anchor.expected_tweet_id,
                "expected_media_id": anchor.expected_media_id,
                "coherent_visual_match": coherent,
                "match_rank": result_ids.index(anchor.expected_tweet_id) + 1 if match else None,
                "matched_media_id": match.matched_media_id if match else None,
                "matched_modalities": list(match.matched_modalities) if match else [],
                "result_tweet_ids": result_ids,
                "duplicate_tweet_ids": duplicates,
            }
        )

    total = len(anchors)
    pass_rate = passed / total if total else 0.0
    accepted = (
        total >= MINIMUM_ANCHORS and pass_rate >= MINIMUM_PASS_RATE and duplicate_results == 0
    )
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": {
            "anchors": total,
            "minimum_anchors": MINIMUM_ANCHORS,
            "passed": passed,
            "pass_rate": pass_rate,
            "minimum_pass_rate": MINIMUM_PASS_RATE,
            "duplicate_results": duplicate_results,
            "accepted": accepted,
        },
        "anchors": reviews,
    }
