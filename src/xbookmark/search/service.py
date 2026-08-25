from __future__ import annotations

from xbookmark.db import ArchiveDB
from xbookmark.index.fts import exact_search
from xbookmark.index.hybrid import HybridSearchBackend
from xbookmark.models import SearchQuery, SearchResult
from xbookmark.search.filters import parse_query


class SearchService:
    def __init__(self, db: ArchiveDB, hybrid_index: HybridSearchBackend | None = None) -> None:
        self.db = db
        self.hybrid_index = hybrid_index

    def search(
        self, query: str, limit: int = 20, *, include_children: bool = True
    ) -> list[SearchResult]:
        parsed = parse_query(query)
        if not include_children:
            parsed = parsed.model_copy(update={"kind": "tweet"})
        if self.hybrid_index is None or not parsed.text:
            return exact_search(self.db, parsed, limit=limit)

        hits = self.hybrid_index.search(parsed, limit=max(limit * 4, 20))
        if not hits:
            return exact_search(self.db, parsed, limit=limit)

        allowed_tweet_ids: set[str] | None = None
        if any(
            value is not None
            for value in (
                parsed.from_username,
                parsed.domain,
                parsed.folder,
                parsed.has_media,
                parsed.has_link,
                parsed.after,
                parsed.before,
            )
        ):
            filter_query = SearchQuery(
                text="",
                from_username=parsed.from_username,
                domain=parsed.domain,
                folder=parsed.folder,
                has_media=parsed.has_media,
                has_link=parsed.has_link,
                kind=None,
                after=parsed.after,
                before=parsed.before,
            )
            allowed_tweet_ids = {
                result.tweet_id for result in self.db.search(filter_query, limit=100_000)
            }

        output: list[SearchResult] = []
        seen: set[str] = set()
        for hit in hits:
            if parsed.kind is not None and hit.kind != parsed.kind:
                continue
            tweet_id = hit.parent_tweet_id
            if not tweet_id or tweet_id in seen:
                continue
            if allowed_tweet_ids is not None and tweet_id not in allowed_tweet_ids:
                continue
            result = self.db.search_result_for_tweet(
                tweet_id,
                matched_document_kind=hit.kind,
                snippet=hit.text,
                fused_score=hit.fused_score,
                keyword_rank=hit.keyword_rank,
                dense_rank=hit.dense_rank,
            )
            if result is None:
                continue
            seen.add(tweet_id)
            output.append(result)
            if len(output) >= limit:
                break
        return output

    def related(self, tweet_id: str, limit: int = 20) -> list[SearchResult]:
        if self.hybrid_index is None:
            return []
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            return []
        parsed = SearchQuery(text=str(detail["text"]))
        hits = self.hybrid_index.search(parsed, limit=max(limit * 4, 20))
        output: list[SearchResult] = []
        seen = {tweet_id}
        for hit in hits:
            candidate_id = hit.parent_tweet_id
            if not candidate_id or candidate_id in seen:
                continue
            result = self.db.search_result_for_tweet(
                candidate_id,
                matched_document_kind=hit.kind,
                snippet=hit.text,
                fused_score=hit.fused_score,
                keyword_rank=hit.keyword_rank,
                dense_rank=hit.dense_rank,
            )
            if result is None:
                continue
            seen.add(candidate_id)
            output.append(result)
            if len(output) >= limit:
                break
        return output
