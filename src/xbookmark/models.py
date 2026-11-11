from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class SourceAuthor(FrozenModel):
    author_id: str
    username: str
    display_name: str
    bio: str | None = None
    profile_url: str | None = None
    avatar_url: str | None = None


class SourceMedia(FrozenModel):
    media_id: str
    media_type: str
    source_url: str
    mime_type: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    alt_text: str | None = None
    local_source_path: str | None = None


class SourceLink(FrozenModel):
    url: str
    display_url: str | None = None


class SourceBookmark(FrozenModel):
    tweet_id: str
    canonical_url: str
    text: str
    created_at: datetime | None = None
    bookmarked_at: datetime | None = None
    language: str | None = None
    conversation_id: str | None = None
    in_reply_to_tweet_id: str | None = None
    quoted_tweet_id: str | None = None
    author: SourceAuthor
    collections: tuple[str, ...] = ()
    media: tuple[SourceMedia, ...] = ()
    links: tuple[SourceLink, ...] = ()
    raw_payload: dict[str, Any]
    source_adapter: str = "unknown"
    source_revision: str | None = None
    upstream_status: Literal["unknown", "available", "deleted", "unbookmarked"] = "unknown"


class SourceCursor(FrozenModel):
    value: str


class SearchQuery(FrozenModel):
    text: str = ""
    from_username: str | None = None
    domain: str | None = None
    folder: str | None = None
    has_media: bool | None = None
    has_link: bool | None = None
    kind: str | None = None
    after: date | None = None
    before: date | None = None


class SearchResult(FrozenModel):
    tweet_id: str
    canonical_url: str
    text: str
    author_username: str
    author_display_name: str
    saved_at: datetime | None = None
    matched_document_id: str | None = None
    evidence_status: str = "available"
    source_read_status: str = "not_opened"
    content_hash: str | None = None
    observed_at: str | None = None
    source_url: str | None = None
    matched_document_kind: str = "tweet"
    matched_modalities: tuple[Literal["text", "visual"], ...] = ("text",)
    matched_media_id: str | None = None
    snippet: str
    text_has_more: bool = False
    fused_score: float | None = None
    text_rank: int | None = None
    visual_rank: int | None = None
    keyword_rank: int | None = None
    dense_rank: int | None = None
    media_count: int = 0
    linked_domains: tuple[str, ...] = ()


class UpsertResult(FrozenModel):
    inserted: bool
    updated: bool
    raw_record_id: int


class DocumentRecord(FrozenModel):
    document_id: str
    parent_tweet_id: str
    kind: str
    text: str
    content_hash: str
    provenance: dict[str, Any] = Field(default_factory=dict)


class IndexHit(FrozenModel):
    content_hash: str | None = None
    document_id: str
    parent_tweet_id: str | None = None
    kind: str = "tweet"
    text: str = ""
    matched_modalities: tuple[Literal["text", "visual"], ...] = ("text",)
    matched_media_id: str | None = None
    text_rank: int | None = None
    visual_rank: int | None = None
    keyword_rank: int | None = None
    dense_rank: int | None = None
    fused_score: float = 0.0


class CheckResult(FrozenModel):
    name: str
    status: Literal["ok", "warning", "error"]
    message: str
