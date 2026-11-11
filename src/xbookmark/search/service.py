from __future__ import annotations

from datetime import UTC

from xbookmark.db import ArchiveDB
from xbookmark.evidence import domain_matches
from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.index.fts import exact_search
from xbookmark.index.hybrid import HybridSearchBackend, parent_reciprocal_rank_fusion
from xbookmark.index.visual import VisualSearchBackend
from xbookmark.models import IndexHit, SearchQuery, SearchResult
from xbookmark.search.filters import parse_query


class SearchService:
    def __init__(
        self,
        db: ArchiveDB,
        hybrid_index: HybridSearchBackend | None = None,
        visual_index: VisualSearchBackend | None = None,
    ) -> None:
        self.db = db
        self.hybrid_index = hybrid_index
        self.visual_index = visual_index
        self.warnings: list[str] = []

    def search(
        self,
        query: str,
        limit: int = 20,
        *,
        include_children: bool = True,
        visual_recall: bool = False,
    ) -> list[SearchResult]:
        parsed = parse_query(query)
        if not include_children:
            parsed = parsed.model_copy(update={"kind": "tweet"})
        if not parsed.text:
            return exact_search(self.db, parsed, limit=limit)

        exact_hits = exact_search(self.db, parsed, limit=limit)
        self.warnings = []
        try:
            semantic_hits = (
                self.hybrid_index.search(parsed, limit=max(limit * 8, 100))
                if self.hybrid_index is not None
                else []
            )
        except Exception as exc:
            self.warnings.append(f"text semantic backend unavailable: {type(exc).__name__}")
            semantic_hits = []
        visual_hits = [
            hit
            for hit in self._visual_search(parsed, max(limit * 4, 20))
            if self.db.current_visual(hit.matched_media_id, hit.parent_tweet_id, hit.content_hash)
        ]
        if not semantic_hits and not visual_hits:
            return exact_hits
        semantic_hits = [
            hit
            for hit in semantic_hits
            if (parsed.kind is None or hit.kind == parsed.kind)
            and self.db.current_document(hit.document_id, hit.parent_tweet_id, hit.content_hash)
        ]
        text_hits = self._index_hits(exact_hits)
        text_hits.extend(semantic_hits)
        hits = parent_reciprocal_rank_fusion(
            text_hits,
            visual_hits,
            visual_weight=2.0 if visual_recall else 1.0,
        )

        output: list[SearchResult] = []
        for hit in hits:
            if len(output) >= limit:
                break
            if parsed.kind is not None and hit.kind != parsed.kind:
                continue
            tweet_id = hit.parent_tweet_id
            if not tweet_id:
                continue
            result = self.db.search_result_for_tweet(
                tweet_id,
                matched_document_id=hit.document_id,
                expected_hash=hit.content_hash,
                matched_document_kind=hit.kind,
                matched_modalities=hit.matched_modalities,
                matched_media_id=hit.matched_media_id,
                snippet=hit.text or None,
                fused_score=hit.fused_score,
                text_rank=hit.text_rank,
                visual_rank=hit.visual_rank,
                keyword_rank=hit.keyword_rank,
                dense_rank=hit.dense_rank,
            )
            if result is None:
                continue
            if not self._matches_filters(result, parsed):
                continue
            output.append(result)
        if len(output) < limit:
            self.warnings.append(
                "retrieval is bounded; unreturned filtered or alternate-query matches may remain"
            )
        return output

    @staticmethod
    def _index_hits(results: list[SearchResult]) -> list[IndexHit]:
        return [
            IndexHit(
                document_id=result.matched_document_id or f"tweet:{result.tweet_id}",
                content_hash=result.content_hash,
                parent_tweet_id=result.tweet_id,
                kind=result.matched_document_kind,
                text=result.snippet,
                text_rank=position,
                keyword_rank=result.keyword_rank,
            )
            for position, result in enumerate(results, start=1)
        ]

    def _visual_search(self, query: SearchQuery, limit: int) -> list[IndexHit]:
        if self.visual_index is None:
            return []
        try:
            return self.visual_index.search(query, limit)
        except Exception as exc:
            self.warnings.append(f"visual backend unavailable: {type(exc).__name__}")
            # Visual coverage is optional; text retrieval remains authoritative.
            return []

    def _matches_filters(self, result: SearchResult, query: SearchQuery) -> bool:
        if query.from_username and result.author_username.lower() != query.from_username.lower():
            return False
        if query.has_media and result.media_count == 0:
            return False
        if query.has_link and not result.linked_domains:
            return False
        if query.domain:
            domain = query.domain.lower()
            if not any(domain_matches("https://" + item, domain) for item in result.linked_domains):
                return False
        saved_date = (
            result.saved_at.replace(tzinfo=UTC).date()
            if result.saved_at and result.saved_at.tzinfo is None
            else result.saved_at.astimezone(UTC).date()
            if result.saved_at
            else None
        )
        if query.after and (saved_date is None or saved_date <= query.after):
            return False
        if query.before and (saved_date is None or saved_date >= query.before):
            return False
        if query.folder:
            detail = self.db.get_bookmark(result.tweet_id)
            collections = detail.get("collections", []) if detail else []
            if not any(str(item).lower() == query.folder.lower() for item in collections):
                return False
        return True

    def related(
        self, tweet_id: str, limit: int = 20, *, visual_recall: bool = False
    ) -> list[SearchResult]:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        if self.hybrid_index is None and self.visual_index is None:
            raise OptionalFeatureUnavailable("semantic related search", extra="search")
        parsed = SearchQuery(text=str(detail["text"]))
        candidate_limit = max(limit * 4, 20)
        text_hits = (
            self.hybrid_index.search(parsed, limit=candidate_limit)
            if self.hybrid_index is not None
            else []
        )
        text_hits = [
            hit
            for hit in text_hits
            if self.db.current_document(hit.document_id, hit.parent_tweet_id, hit.content_hash)
        ]
        visual_hits = [
            hit
            for hit in self._visual_related(tweet_id, parsed, candidate_limit)
            if self.db.current_visual(hit.matched_media_id, hit.parent_tweet_id, hit.content_hash)
        ]
        hits = parent_reciprocal_rank_fusion(
            text_hits,
            visual_hits,
            visual_weight=2.0 if visual_recall else 1.0,
        )
        output: list[SearchResult] = []
        seen = {tweet_id}
        for hit in hits:
            candidate_id = hit.parent_tweet_id
            if not candidate_id or candidate_id in seen:
                continue
            result = self.db.search_result_for_tweet(
                candidate_id,
                matched_document_id=hit.document_id,
                expected_hash=hit.content_hash,
                matched_document_kind=hit.kind,
                matched_modalities=hit.matched_modalities,
                matched_media_id=hit.matched_media_id,
                snippet=hit.text or None,
                fused_score=hit.fused_score,
                text_rank=hit.text_rank,
                visual_rank=hit.visual_rank,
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

    def _visual_related(self, tweet_id: str, query: SearchQuery, limit: int) -> list[IndexHit]:
        if self.visual_index is None:
            return []
        try:
            return self.visual_index.related(tweet_id, limit) or self.visual_index.search(
                query, limit
            )
        except Exception:
            return []
