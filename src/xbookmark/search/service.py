from __future__ import annotations

from xbookmark.db import ArchiveDB
from xbookmark.index.embeddings import OptionalFeatureUnavailable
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

        exact_hits = exact_search(self.db, parsed, limit=limit)
        hits = self.hybrid_index.search(parsed, limit=max(limit * 4, 20))
        if not hits:
            return exact_hits

        output = list(exact_hits)
        seen = {result.tweet_id for result in exact_hits}
        for hit in hits:
            if len(output) >= limit:
                break
            if parsed.kind is not None and hit.kind != parsed.kind:
                continue
            tweet_id = hit.parent_tweet_id
            if not tweet_id or tweet_id in seen:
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
            if not self._matches_filters(result, parsed):
                continue
            seen.add(tweet_id)
            output.append(result)
            if len(output) >= limit:
                break
        return output

    def _matches_filters(self, result: SearchResult, query: SearchQuery) -> bool:
        if query.from_username and result.author_username.lower() != query.from_username.lower():
            return False
        if query.has_media and result.media_count == 0:
            return False
        if query.has_link and not result.linked_domains:
            return False
        if query.domain:
            domain = query.domain.lower()
            if not any(
                item.lower() == domain or item.lower().endswith(f".{domain}")
                for item in result.linked_domains
            ):
                return False
        if query.after and (result.saved_at is None or result.saved_at.date() <= query.after):
            return False
        if query.before and (result.saved_at is None or result.saved_at.date() >= query.before):
            return False
        if query.folder:
            detail = self.db.get_bookmark(result.tweet_id)
            collections = detail.get("collections", []) if detail else []
            if not any(str(item).lower() == query.folder.lower() for item in collections):
                return False
        return True

    def related(self, tweet_id: str, limit: int = 20) -> list[SearchResult]:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        if self.hybrid_index is None:
            raise OptionalFeatureUnavailable("semantic related search", extra="search")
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
