from __future__ import annotations

import json
import sqlite3
import zlib
from collections.abc import Iterator
from contextlib import nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from xbookmark.media import is_static_image
from xbookmark.models import (
    DocumentRecord,
    SearchQuery,
    SearchResult,
    SourceBookmark,
    SourceCursor,
    UpsertResult,
)
from xbookmark.provenance import canonical_json_bytes, canonical_json_hash


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _url_host(url: str | None) -> str | None:
    try:
        return urlparse(url).hostname if url else None
    except ValueError:
        return None


def _url_has_domain(url: str | None, domain: str) -> bool:
    host = _url_host(url)
    domain = domain.lower()
    return host is not None and (host == domain or host.endswith(f".{domain}"))


class ArchiveDB:
    def __init__(self, path: Path, connection: sqlite3.Connection) -> None:
        self.path = path
        self.connection = connection
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("url_has_domain", 2, _url_has_domain, deterministic=True)

    @classmethod
    def open(cls, path: Path) -> ArchiveDB:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        db = cls(path, conn)
        db.migrate()
        return db

    def migrate(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS raw_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_adapter TEXT NOT NULL,
                external_record_key TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                payload_zlib BLOB NOT NULL,
                observed_at TEXT NOT NULL,
                UNIQUE(source_adapter, external_record_key, content_hash)
            );
            CREATE TABLE IF NOT EXISTS authors (
                author_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                display_name TEXT NOT NULL,
                bio TEXT,
                profile_url TEXT,
                avatar_url TEXT,
                raw_record_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(raw_record_id) REFERENCES raw_records(id)
            );
            CREATE TABLE IF NOT EXISTS bookmarks (
                tweet_id TEXT PRIMARY KEY,
                canonical_url TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT,
                first_bookmarked_at TEXT,
                last_seen_bookmarked_at TEXT,
                source_adapter TEXT NOT NULL,
                source_revision TEXT,
                language TEXT,
                conversation_id TEXT,
                in_reply_to_tweet_id TEXT,
                quoted_tweet_id TEXT,
                author_id TEXT NOT NULL,
                raw_record_id INTEGER NOT NULL,
                is_deleted_upstream INTEGER NOT NULL DEFAULT 0,
                ingested_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(author_id) REFERENCES authors(author_id),
                FOREIGN KEY(raw_record_id) REFERENCES raw_records(id)
            );
            CREATE TABLE IF NOT EXISTS bookmark_collections (
                tweet_id TEXT NOT NULL,
                name TEXT NOT NULL,
                PRIMARY KEY(tweet_id, name),
                FOREIGN KEY(tweet_id) REFERENCES bookmarks(tweet_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS media (
                media_id TEXT PRIMARY KEY,
                tweet_id TEXT NOT NULL,
                source_url TEXT NOT NULL,
                media_type TEXT NOT NULL,
                mime_type TEXT,
                width INTEGER,
                height INTEGER,
                duration_seconds REAL,
                alt_text TEXT,
                local_source_path TEXT,
                local_relative_path TEXT,
                file_sha256 TEXT,
                remote_etag TEXT,
                remote_last_modified TEXT,
                download_status TEXT NOT NULL DEFAULT 'pending',
                ocr_text TEXT,
                vision_description TEXT,
                transcript TEXT,
                error_state TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(tweet_id) REFERENCES bookmarks(tweet_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tweet_id TEXT NOT NULL,
                original_url TEXT NOT NULL,
                resolved_url TEXT,
                http_status INTEGER,
                content_type TEXT,
                title TEXT,
                author TEXT,
                publication_date TEXT,
                extracted_markdown TEXT,
                extracted_text TEXT,
                crawled_at TEXT,
                content_hash TEXT,
                UNIQUE(tweet_id, original_url),
                FOREIGN KEY(tweet_id) REFERENCES bookmarks(tweet_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                parent_tweet_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                provenance_json TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                dirty INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(parent_tweet_id) REFERENCES bookmarks(tweet_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_key TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                retry_count INTEGER NOT NULL DEFAULT 0,
                error_class TEXT,
                error_message TEXT,
                available_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS source_checkpoints (
                source_adapter TEXT PRIMARY KEY,
                cursor_value TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bookmarks_author ON bookmarks(author_id);
            CREATE INDEX IF NOT EXISTS idx_bookmarks_created ON bookmarks(created_at);
            CREATE INDEX IF NOT EXISTS idx_documents_parent ON documents(parent_tweet_id);
            CREATE INDEX IF NOT EXISTS idx_links_tweet ON links(tweet_id);
            CREATE INDEX IF NOT EXISTS idx_media_tweet ON media(tweet_id);
            """
        )
        if "alt_text" not in {
            str(row["name"]) for row in self.connection.execute("PRAGMA table_info(media)")
        }:
            self.connection.execute("ALTER TABLE media ADD COLUMN alt_text TEXT")
        # Some custom SQLite builds omit FTS5. Exact search falls back to LIKE.
        with suppress(sqlite3.OperationalError):
            self.connection.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts
                USING fts5(document_id UNINDEXED, parent_tweet_id UNINDEXED, kind UNINDEXED, text);
                CREATE TRIGGER IF NOT EXISTS documents_fts_insert AFTER INSERT ON documents BEGIN
                    INSERT INTO documents_fts(document_id, parent_tweet_id, kind, text)
                    VALUES (new.document_id, new.parent_tweet_id, new.kind, new.text);
                END;
                CREATE TRIGGER IF NOT EXISTS documents_fts_delete AFTER DELETE ON documents BEGIN
                    DELETE FROM documents_fts WHERE document_id = old.document_id;
                END;
                CREATE TRIGGER IF NOT EXISTS documents_fts_update AFTER UPDATE ON documents BEGIN
                    DELETE FROM documents_fts WHERE document_id = old.document_id;
                    INSERT INTO documents_fts(document_id, parent_tweet_id, kind, text)
                    VALUES (new.document_id, new.parent_tweet_id, new.kind, new.text);
                END;
                INSERT INTO documents_fts(document_id, parent_tweet_id, kind, text)
                SELECT d.document_id, d.parent_tweet_id, d.kind, d.text
                FROM documents d
                WHERE NOT EXISTS (
                    SELECT 1 FROM documents_fts f WHERE f.document_id = d.document_id
                );
                """
            )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def count(self, table: str) -> int:
        allowed = {
            "raw_records",
            "authors",
            "bookmarks",
            "bookmark_collections",
            "media",
            "links",
            "documents",
            "jobs",
        }
        if table not in allowed:
            raise ValueError(f"unsupported table: {table}")
        row = self.connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        return int(row["n"])

    def _store_raw(self, bookmark: SourceBookmark) -> int:
        content_hash = canonical_json_hash(bookmark.raw_payload)
        compressed = zlib.compress(canonical_json_bytes(bookmark.raw_payload), level=9)
        now = _utcnow()
        self.connection.execute(
            """
            INSERT OR IGNORE INTO raw_records
                (source_adapter, external_record_key, content_hash, payload_zlib, observed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (bookmark.source_adapter, bookmark.tweet_id, content_hash, compressed, now),
        )
        row = self.connection.execute(
            """
            SELECT id FROM raw_records
            WHERE source_adapter = ? AND external_record_key = ? AND content_hash = ?
            """,
            (bookmark.source_adapter, bookmark.tweet_id, content_hash),
        ).fetchone()
        return int(row["id"])

    def upsert_source_bookmark(
        self, bookmark: SourceBookmark, *, commit: bool = True
    ) -> UpsertResult:
        now = _utcnow()
        existing = self.connection.execute(
            "SELECT raw_record_id, source_revision FROM bookmarks WHERE tweet_id = ?",
            (bookmark.tweet_id,),
        ).fetchone()
        stored_alt_text = {
            str(row["media_id"]): row["alt_text"]
            for row in self.connection.execute(
                "SELECT media_id, alt_text FROM media WHERE tweet_id = ?", (bookmark.tweet_id,)
            )
        }
        transaction = self.connection if commit else nullcontext()
        with transaction:
            raw_record_id = self._store_raw(bookmark)
            if (
                existing is not None
                and int(existing["raw_record_id"]) == raw_record_id
                and existing["source_revision"] == bookmark.source_revision
                and not any(
                    media.alt_text is not None
                    and stored_alt_text.get(media.media_id) != media.alt_text
                    for media in bookmark.media
                )
            ):
                return UpsertResult(inserted=False, updated=False, raw_record_id=raw_record_id)
            self.connection.execute(
                """
                INSERT INTO authors
                    (author_id, username, display_name, bio, profile_url, avatar_url,
                     raw_record_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(author_id) DO UPDATE SET
                    username=excluded.username,
                    display_name=excluded.display_name,
                    bio=COALESCE(excluded.bio, authors.bio),
                    profile_url=COALESCE(excluded.profile_url, authors.profile_url),
                    avatar_url=COALESCE(excluded.avatar_url, authors.avatar_url),
                    raw_record_id=excluded.raw_record_id,
                    updated_at=excluded.updated_at
                """,
                (
                    bookmark.author.author_id,
                    bookmark.author.username,
                    bookmark.author.display_name,
                    bookmark.author.bio,
                    bookmark.author.profile_url,
                    bookmark.author.avatar_url,
                    raw_record_id,
                    now,
                    now,
                ),
            )
            first_bookmarked = bookmark.bookmarked_at.isoformat() if bookmark.bookmarked_at else now
            last_seen = bookmark.bookmarked_at.isoformat() if bookmark.bookmarked_at else now
            self.connection.execute(
                """
                INSERT INTO bookmarks
                    (tweet_id, canonical_url, text, created_at, first_bookmarked_at,
                     last_seen_bookmarked_at, source_adapter, source_revision, language,
                     conversation_id, in_reply_to_tweet_id, quoted_tweet_id, author_id,
                     raw_record_id, ingested_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tweet_id) DO UPDATE SET
                    canonical_url=excluded.canonical_url,
                    text=excluded.text,
                    created_at=COALESCE(excluded.created_at, bookmarks.created_at),
                    last_seen_bookmarked_at=excluded.last_seen_bookmarked_at,
                    source_adapter=excluded.source_adapter,
                    source_revision=excluded.source_revision,
                    language=COALESCE(excluded.language, bookmarks.language),
                    conversation_id=COALESCE(excluded.conversation_id, bookmarks.conversation_id),
                    in_reply_to_tweet_id=excluded.in_reply_to_tweet_id,
                    quoted_tweet_id=excluded.quoted_tweet_id,
                    author_id=excluded.author_id,
                    raw_record_id=excluded.raw_record_id,
                    is_deleted_upstream=0,
                    updated_at=excluded.updated_at
                """,
                (
                    bookmark.tweet_id,
                    bookmark.canonical_url,
                    bookmark.text,
                    bookmark.created_at.isoformat() if bookmark.created_at else None,
                    first_bookmarked,
                    last_seen,
                    bookmark.source_adapter,
                    bookmark.source_revision,
                    bookmark.language,
                    bookmark.conversation_id,
                    bookmark.in_reply_to_tweet_id,
                    bookmark.quoted_tweet_id,
                    bookmark.author.author_id,
                    raw_record_id,
                    now,
                    now,
                ),
            )
            for name in bookmark.collections:
                self.connection.execute(
                    "INSERT OR IGNORE INTO bookmark_collections (tweet_id, name) VALUES (?, ?)",
                    (bookmark.tweet_id, name),
                )
            for media in bookmark.media:
                self.connection.execute(
                    """
                    INSERT INTO media
                        (media_id, tweet_id, source_url, media_type, mime_type, width, height,
                         duration_seconds, alt_text, local_source_path, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(media_id) DO UPDATE SET
                        tweet_id=excluded.tweet_id,
                        source_url=excluded.source_url,
                        media_type=excluded.media_type,
                        mime_type=excluded.mime_type,
                        width=excluded.width,
                        height=excluded.height,
                        duration_seconds=excluded.duration_seconds,
                        alt_text=COALESCE(excluded.alt_text, media.alt_text),
                        local_source_path=COALESCE(
                            excluded.local_source_path,
                            media.local_source_path
                        ),
                        updated_at=excluded.updated_at
                    """,
                    (
                        media.media_id,
                        bookmark.tweet_id,
                        media.source_url,
                        media.media_type,
                        media.mime_type,
                        media.width,
                        media.height,
                        media.duration_seconds,
                        media.alt_text,
                        media.local_source_path,
                        now,
                    ),
                )
                if media.alt_text and is_static_image(media.media_type, media.mime_type):
                    alt_hash = canonical_json_hash(
                        {
                            "kind": "image_alt_text",
                            "tweet_id": bookmark.tweet_id,
                            "media_id": media.media_id,
                            "text": media.alt_text,
                        }
                    )
                    self.upsert_document(
                        document_id=f"image_alt_text:{media.media_id}",
                        parent_tweet_id=bookmark.tweet_id,
                        kind="image_alt_text",
                        text=media.alt_text,
                        provenance={
                            "source": bookmark.source_adapter,
                            "raw_record_id": raw_record_id,
                            "media_id": media.media_id,
                            "source_url": media.source_url,
                        },
                        content_hash=alt_hash,
                        commit=False,
                    )
            for link in bookmark.links:
                self.connection.execute(
                    """
                    INSERT INTO links (tweet_id, original_url)
                    VALUES (?, ?)
                    ON CONFLICT(tweet_id, original_url) DO NOTHING
                    """,
                    (bookmark.tweet_id, link.url),
                )
            document_hash = canonical_json_hash(
                {"kind": "tweet", "tweet_id": bookmark.tweet_id, "text": bookmark.text}
            )
            self.connection.execute(
                """
                INSERT INTO documents
                    (document_id, parent_tweet_id, kind, text, provenance_json,
                     content_hash, dirty, created_at, updated_at)
                VALUES (?, ?, 'tweet', ?, ?, ?, 1, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    parent_tweet_id=excluded.parent_tweet_id,
                    kind=excluded.kind,
                    text=excluded.text,
                    provenance_json=excluded.provenance_json,
                    content_hash=excluded.content_hash,
                    dirty=CASE
                        WHEN documents.content_hash != excluded.content_hash THEN 1
                        ELSE documents.dirty
                    END,
                    updated_at=excluded.updated_at
                """,
                (
                    f"tweet:{bookmark.tweet_id}",
                    bookmark.tweet_id,
                    bookmark.text,
                    json.dumps({"source": bookmark.source_adapter, "raw_record_id": raw_record_id}),
                    document_hash,
                    now,
                    now,
                ),
            )
            article = bookmark.raw_payload.get("article")
            if isinstance(article, dict):
                article_parts = [
                    str(article.get(key)).strip()
                    for key in ("title", "summary_text", "content_text")
                    if article.get(key) and str(article.get(key)).strip()
                ]
                if article_parts:
                    article_text = "\n\n".join(article_parts)
                    article_hash = canonical_json_hash(
                        {"kind": "x_article", "tweet_id": bookmark.tweet_id, "text": article_text}
                    )
                    self.upsert_document(
                        document_id=f"x_article:{bookmark.tweet_id}",
                        parent_tweet_id=bookmark.tweet_id,
                        kind="x_article",
                        text=article_text,
                        provenance={
                            "source": bookmark.source_adapter,
                            "raw_record_id": raw_record_id,
                            "article_id": article.get("article_id"),
                            "canonical_url": article.get("canonical_url"),
                        },
                        content_hash=article_hash,
                        commit=False,
                    )
        return UpsertResult(
            inserted=existing is None, updated=existing is not None, raw_record_id=raw_record_id
        )

    def get_source_checkpoint(self, source_adapter: str) -> SourceCursor | None:
        row = self.connection.execute(
            "SELECT cursor_value FROM source_checkpoints WHERE source_adapter = ?",
            (source_adapter,),
        ).fetchone()
        if row is None or row["cursor_value"] is None:
            return None
        return SourceCursor(value=str(row["cursor_value"]))

    def set_source_checkpoint(
        self, source_adapter: str, cursor: SourceCursor | None, *, commit: bool = True
    ) -> None:
        transaction = self.connection if commit else nullcontext()
        with transaction:
            self.connection.execute(
                """
                INSERT INTO source_checkpoints (source_adapter, cursor_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source_adapter) DO UPDATE SET
                    cursor_value=excluded.cursor_value, updated_at=excluded.updated_at
                """,
                (source_adapter, cursor.value if cursor else None, _utcnow()),
            )

    def get_bookmark(self, tweet_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT b.*, a.username, a.display_name, a.bio, a.profile_url, a.avatar_url,
                   r.payload_zlib
            FROM bookmarks b
            JOIN authors a ON a.author_id = b.author_id
            JOIN raw_records r ON r.id = b.raw_record_id
            WHERE b.tweet_id = ?
            """,
            (tweet_id,),
        ).fetchone()
        if row is None:
            return None
        collections = [
            str(item["name"])
            for item in self.connection.execute(
                "SELECT name FROM bookmark_collections WHERE tweet_id = ? ORDER BY name",
                (tweet_id,),
            ).fetchall()
        ]
        media = [
            dict(item)
            for item in self.connection.execute(
                "SELECT * FROM media WHERE tweet_id = ?", (tweet_id,)
            )
        ]
        links = [
            dict(item)
            for item in self.connection.execute(
                "SELECT * FROM links WHERE tweet_id = ?", (tweet_id,)
            )
        ]
        payload = json.loads(zlib.decompress(row["payload_zlib"]).decode("utf-8"))
        return {
            "tweet_id": row["tweet_id"],
            "canonical_url": row["canonical_url"],
            "text": row["text"],
            "created_at": row["created_at"],
            "first_bookmarked_at": row["first_bookmarked_at"],
            "last_seen_bookmarked_at": row["last_seen_bookmarked_at"],
            "conversation_id": row["conversation_id"],
            "quoted_tweet_id": row["quoted_tweet_id"],
            "author": {
                "author_id": row["author_id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "bio": row["bio"],
                "profile_url": row["profile_url"],
                "avatar_url": row["avatar_url"],
            },
            "collections": collections,
            "media": media,
            "links": links,
            "raw_payload": payload,
            "raw_record_id": row["raw_record_id"],
            "source_adapter": row["source_adapter"],
        }

    def get_bookmark_evidence(self, tweet_id: str) -> dict[str, Any] | None:
        detail = self.get_bookmark(tweet_id)
        if detail is None:
            return None
        detail.pop("raw_payload")
        row = self.connection.execute(
            "SELECT source_revision FROM bookmarks WHERE tweet_id = ?", (tweet_id,)
        ).fetchone()
        detail["source_revision"] = row["source_revision"]
        for link in detail["links"]:
            link["has_extracted_text"] = bool(
                link.pop("extracted_text", None) or link.get("extracted_markdown")
            )
            link.pop("extracted_markdown", None)
        for media in detail["media"]:
            for field in ("ocr_text", "vision_description", "transcript"):
                media[f"has_{field}"] = bool(media.pop(field, None))
        detail["documents"] = [
            {
                "document_id": item["document_id"],
                "kind": item["kind"],
                "content_hash": item["content_hash"],
                "provenance": json.loads(item["provenance_json"]),
            }
            for item in self.connection.execute(
                "SELECT document_id, kind, content_hash, provenance_json FROM documents "
                "WHERE parent_tweet_id = ? ORDER BY document_id",
                (tweet_id,),
            )
        ]
        return detail

    def search(self, query: SearchQuery, limit: int = 20) -> list[SearchResult]:
        if query.text.strip():
            return self._search_documents(query, limit=limit)
        clauses = ["b.is_deleted_upstream = 0"]
        params: list[Any] = []
        if query.from_username:
            clauses.append("LOWER(a.username) = LOWER(?)")
            params.append(query.from_username)
        if query.folder:
            clauses.append(
                "EXISTS (SELECT 1 FROM bookmark_collections c "
                "WHERE c.tweet_id=b.tweet_id AND LOWER(c.name)=LOWER(?))"
            )
            params.append(query.folder)
        if query.has_media:
            clauses.append("EXISTS (SELECT 1 FROM media m WHERE m.tweet_id=b.tweet_id)")
        if query.has_link:
            clauses.append("EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id)")
        if query.domain:
            clauses.append(
                "EXISTS (SELECT 1 FROM links l "
                "WHERE l.tweet_id=b.tweet_id AND "
                "(url_has_domain(l.original_url, ?) OR url_has_domain(l.resolved_url, ?)))"
            )
            params.extend([query.domain, query.domain])
        if query.after:
            clauses.append("DATE(COALESCE(b.first_bookmarked_at, b.created_at)) > DATE(?)")
            params.append(query.after.isoformat())
        if query.before:
            clauses.append("DATE(COALESCE(b.first_bookmarked_at, b.created_at)) < DATE(?)")
            params.append(query.before.isoformat())
        params.append(limit)
        rows = self.connection.execute(
            f"""
            SELECT b.tweet_id, b.canonical_url, b.text, b.first_bookmarked_at,
                   a.username, a.display_name,
                   (SELECT COUNT(*) FROM media m WHERE m.tweet_id=b.tweet_id) AS media_count
            FROM bookmarks b
            JOIN authors a ON a.author_id=b.author_id
            WHERE {" AND ".join(clauses)}
            ORDER BY
                CASE
                    WHEN b.source_adapter = 'tweetxvault'
                         AND b.source_revision GLOB '[0-9]*'
                    THEN CAST(b.source_revision AS INTEGER)
                END DESC,
                COALESCE(b.first_bookmarked_at, b.created_at) DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        output: list[SearchResult] = []
        for row in rows:
            link_rows = self.connection.execute(
                "SELECT original_url, resolved_url FROM links WHERE tweet_id = ?",
                (row["tweet_id"],),
            ).fetchall()
            domains = tuple(
                dict.fromkeys(
                    host
                    for item in link_rows
                    for url in (item["original_url"], item["resolved_url"])
                    if (host := _url_host(url)) is not None
                )
            )
            saved = (
                datetime.fromisoformat(row["first_bookmarked_at"])
                if row["first_bookmarked_at"]
                else None
            )
            output.append(
                SearchResult(
                    tweet_id=str(row["tweet_id"]),
                    canonical_url=str(row["canonical_url"]),
                    text=str(row["text"]),
                    author_username=str(row["username"]),
                    author_display_name=str(row["display_name"]),
                    saved_at=saved,
                    snippet=str(row["text"]),
                    keyword_rank=len(output) + 1,
                    media_count=int(row["media_count"]),
                    linked_domains=domains,
                )
            )
        return output

    def _search_documents(self, query: SearchQuery, limit: int) -> list[SearchResult]:
        metadata_clauses = ["b.is_deleted_upstream = 0"]
        params: list[Any] = []
        if query.from_username:
            metadata_clauses.append("LOWER(a.username) = LOWER(?)")
            params.append(query.from_username)
        if query.folder:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM bookmark_collections c "
                "WHERE c.tweet_id=b.tweet_id AND LOWER(c.name)=LOWER(?))"
            )
            params.append(query.folder)
        if query.has_media:
            metadata_clauses.append("EXISTS (SELECT 1 FROM media m WHERE m.tweet_id=b.tweet_id)")
        if query.has_link:
            metadata_clauses.append("EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id)")
        if query.domain:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id "
                "AND (url_has_domain(l.original_url, ?) OR url_has_domain(l.resolved_url, ?)))"
            )
            params.extend([query.domain, query.domain])
        if query.kind:
            metadata_clauses.append("f.kind = ?")
            params.append(query.kind)
        if query.after:
            metadata_clauses.append("DATE(COALESCE(b.first_bookmarked_at, b.created_at)) > DATE(?)")
            params.append(query.after.isoformat())
        if query.before:
            metadata_clauses.append("DATE(COALESCE(b.first_bookmarked_at, b.created_at)) < DATE(?)")
            params.append(query.before.isoformat())

        terms = [term for term in query.text.split() if term]
        fts_query = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)
        query_params: list[Any] = [fts_query, *params, max(limit * 8, 50)]
        try:
            rows = self.connection.execute(
                f"""
                SELECT f.document_id, f.parent_tweet_id, f.kind, f.text,
                       snippet(documents_fts, 3, '', '', '…', 28) AS snippet,
                       bm25(documents_fts) AS score
                FROM documents_fts f
                JOIN bookmarks b ON b.tweet_id=f.parent_tweet_id
                JOIN authors a ON a.author_id=b.author_id
                WHERE documents_fts MATCH ? AND {" AND ".join(metadata_clauses)}
                ORDER BY score, f.document_id
                LIMIT ?
                """,
                query_params,
            ).fetchall()
        except sqlite3.OperationalError:
            fallback_clauses = list(metadata_clauses)
            fallback_clauses = [clause.replace("f.kind", "d.kind") for clause in fallback_clauses]
            fallback_params = list(params)
            for term in terms:
                fallback_clauses.append("LOWER(d.text) LIKE ?")
                fallback_params.append(f"%{term.lower()}%")
            fallback_params.append(max(limit * 8, 50))
            rows = self.connection.execute(
                f"""
                SELECT d.document_id, d.parent_tweet_id, d.kind, d.text, d.text AS snippet,
                       0.0 AS score
                FROM documents d
                JOIN bookmarks b ON b.tweet_id=d.parent_tweet_id
                JOIN authors a ON a.author_id=b.author_id
                WHERE {" AND ".join(fallback_clauses)}
                ORDER BY d.updated_at DESC
                LIMIT ?
                """,
                fallback_params,
            ).fetchall()

        output: list[SearchResult] = []
        seen: set[str] = set()
        for row in rows:
            tweet_id = str(row["parent_tweet_id"])
            if tweet_id in seen:
                continue
            hydrated = self.search_result_for_tweet(
                tweet_id,
                matched_document_kind=str(row["kind"]),
                snippet=str(row["snippet"] or row["text"]),
                keyword_rank=len(output) + 1,
            )
            if hydrated is None:
                continue
            seen.add(tweet_id)
            output.append(hydrated)
            if len(output) >= limit:
                break
        return output

    def search_result_for_tweet(
        self,
        tweet_id: str,
        *,
        matched_document_kind: str = "tweet",
        matched_modalities: tuple[Literal["text", "visual"], ...] = ("text",),
        matched_media_id: str | None = None,
        snippet: str | None = None,
        fused_score: float | None = None,
        text_rank: int | None = None,
        visual_rank: int | None = None,
        keyword_rank: int | None = None,
        dense_rank: int | None = None,
    ) -> SearchResult | None:
        row = self.connection.execute(
            """
            SELECT b.tweet_id, b.canonical_url, b.text, b.first_bookmarked_at,
                   a.username, a.display_name,
                   (SELECT COUNT(*) FROM media m WHERE m.tweet_id=b.tweet_id) AS media_count
            FROM bookmarks b
            JOIN authors a ON a.author_id=b.author_id
            WHERE b.tweet_id = ? AND b.is_deleted_upstream = 0
            """,
            (tweet_id,),
        ).fetchone()
        if row is None:
            return None
        link_rows = self.connection.execute(
            "SELECT original_url, resolved_url FROM links WHERE tweet_id = ?", (tweet_id,)
        ).fetchall()
        domains = tuple(
            dict.fromkeys(
                host
                for item in link_rows
                for url in (item["original_url"], item["resolved_url"])
                if (host := _url_host(url)) is not None
            )
        )
        saved = (
            datetime.fromisoformat(row["first_bookmarked_at"])
            if row["first_bookmarked_at"]
            else None
        )
        return SearchResult(
            tweet_id=str(row["tweet_id"]),
            canonical_url=str(row["canonical_url"]),
            text=str(row["text"]),
            author_username=str(row["username"]),
            author_display_name=str(row["display_name"]),
            saved_at=saved,
            matched_document_kind=matched_document_kind,
            matched_modalities=matched_modalities,
            matched_media_id=matched_media_id,
            snippet=snippet if snippet is not None else str(row["text"]),
            fused_score=fused_score,
            text_rank=text_rank,
            visual_rank=visual_rank,
            keyword_rank=keyword_rank,
            dense_rank=dense_rank,
            media_count=int(row["media_count"]),
            linked_domains=domains,
        )

    def get_thread(self, tweet_id: str) -> list[dict[str, Any]]:
        seed = self.connection.execute(
            "SELECT COALESCE(conversation_id, tweet_id) AS conversation_id "
            "FROM bookmarks WHERE tweet_id = ?",
            (tweet_id,),
        ).fetchone()
        if seed is None:
            return []
        conversation_id = str(seed["conversation_id"])
        rows = self.connection.execute(
            """
            SELECT b.tweet_id, b.canonical_url, b.text, b.created_at,
                   a.username, a.display_name
            FROM bookmarks b
            JOIN authors a ON a.author_id=b.author_id
            WHERE COALESCE(b.conversation_id, b.tweet_id) = ?
            ORDER BY COALESCE(b.created_at, b.ingested_at), b.tweet_id
            """,
            (conversation_id,),
        ).fetchall()
        return [
            {
                "tweet_id": str(row["tweet_id"]),
                "canonical_url": str(row["canonical_url"]),
                "text": str(row["text"]),
                "created_at": row["created_at"],
                "author": {
                    "username": str(row["username"]),
                    "display_name": str(row["display_name"]),
                },
            }
            for row in rows
        ]

    def search_authors(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        pattern = f"%{query.lower()}%"
        rows = self.connection.execute(
            """
            SELECT author_id, username, display_name, bio, profile_url, avatar_url
            FROM authors
            WHERE LOWER(username) LIKE ?
               OR LOWER(display_name) LIKE ?
               OR LOWER(COALESCE(bio, '')) LIKE ?
            ORDER BY username
            LIMIT ?
            """,
            (pattern, pattern, pattern, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_bookmark_ids(self) -> list[str]:
        rows = self.connection.execute(
            "SELECT tweet_id FROM bookmarks ORDER BY tweet_id"
        ).fetchall()
        return [str(row["tweet_id"]) for row in rows]

    def get_link(self, link_id: int) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM links WHERE id = ?", (link_id,)).fetchone()
        return dict(row) if row is not None else None

    def get_media(self, media_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM media WHERE media_id = ?", (media_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def list_links(self, tweet_id: str | None = None) -> list[dict[str, Any]]:
        if tweet_id is None:
            rows = self.connection.execute("SELECT * FROM links ORDER BY id").fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM links WHERE tweet_id = ? ORDER BY id", (tweet_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def list_media(self, tweet_id: str | None = None) -> list[dict[str, Any]]:
        if tweet_id is None:
            rows = self.connection.execute("SELECT * FROM media ORDER BY media_id").fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM media WHERE tweet_id = ? ORDER BY media_id", (tweet_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_document(
        self,
        document_id: str,
        parent_tweet_id: str,
        kind: str,
        text: str,
        provenance: dict[str, Any],
        content_hash: str,
        *,
        commit: bool = True,
    ) -> None:
        now = _utcnow()
        transaction = self.connection if commit else nullcontext()
        with transaction:
            self.connection.execute(
                """
                INSERT INTO documents
                    (document_id, parent_tweet_id, kind, text, provenance_json, content_hash,
                     dirty, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    text=excluded.text,
                    provenance_json=excluded.provenance_json,
                    content_hash=excluded.content_hash,
                    dirty=CASE
                        WHEN documents.content_hash != excluded.content_hash THEN 1
                        ELSE documents.dirty
                    END,
                    updated_at=excluded.updated_at
                """,
                (
                    document_id,
                    parent_tweet_id,
                    kind,
                    text,
                    json.dumps(provenance, sort_keys=True),
                    content_hash,
                    now,
                    now,
                ),
            )

    def store_link_extraction(self, link_id: int, page: Any) -> None:
        row = self.connection.execute(
            "SELECT tweet_id FROM links WHERE id = ?", (link_id,)
        ).fetchone()
        if row is None:
            raise KeyError(link_id)
        now = _utcnow()
        with self.connection:
            self.connection.execute(
                """
                UPDATE links SET resolved_url=?, http_status=?, content_type=?, title=?, author=?,
                    publication_date=?, extracted_markdown=?, extracted_text=?, crawled_at=?,
                    content_hash=? WHERE id=?
                """,
                (
                    page.resolved_url,
                    page.http_status,
                    page.content_type,
                    page.title,
                    page.author,
                    page.publication_date,
                    page.markdown,
                    page.text,
                    now,
                    page.content_hash,
                    link_id,
                ),
            )
        self.upsert_document(
            f"linked_page:{link_id}",
            str(row["tweet_id"]),
            "linked_page",
            page.text,
            {"link_id": link_id, "resolved_url": page.resolved_url},
            page.content_hash,
        )

    def store_media_asset(self, media_id: str, asset: Any) -> None:
        with self.connection:
            self.connection.execute(
                """
                UPDATE media SET local_relative_path=?, file_sha256=?, download_status='downloaded',
                    error_state=NULL, updated_at=? WHERE media_id=?
                """,
                (asset.relative_path, asset.sha256, _utcnow(), media_id),
            )

    def search_linked_content(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        pattern = f"%{query.lower()}%"
        rows = self.connection.execute(
            """
            SELECT d.document_id, d.parent_tweet_id, d.kind, d.text,
                   b.canonical_url, a.username
            FROM documents d
            JOIN bookmarks b ON b.tweet_id=d.parent_tweet_id
            JOIN authors a ON a.author_id=b.author_id
            WHERE d.kind = 'linked_page' AND LOWER(d.text) LIKE ?
            ORDER BY d.updated_at DESC
            LIMIT ?
            """,
            (pattern, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def store_media_text(
        self,
        media_id: str,
        *,
        kind: str,
        text: str,
        provenance: dict[str, Any],
        content_hash: str,
    ) -> None:
        columns = {
            "image_ocr": "ocr_text",
            "image_description": "vision_description",
            "media_transcript": "transcript",
        }
        try:
            column = columns[kind]
        except KeyError as exc:
            raise ValueError(f"unsupported media text kind: {kind}") from exc
        media = self.get_media(media_id)
        if media is None:
            raise KeyError(media_id)
        with self.connection:
            self.connection.execute(
                f"UPDATE media SET {column} = ?, updated_at = ? WHERE media_id = ?",
                (text, _utcnow(), media_id),
            )
        self.upsert_document(
            f"{kind}:{media_id}",
            str(media["tweet_id"]),
            kind,
            text,
            provenance,
            content_hash,
        )

    def get_media_text(self, media_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT media_id, tweet_id, media_type, source_url, local_relative_path,
                   ocr_text, vision_description, transcript, error_state
            FROM media WHERE media_id = ?
            """,
            (media_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def iter_documents(self, *, dirty_only: bool = False) -> Iterator[DocumentRecord]:
        sql = "SELECT * FROM documents"
        if dirty_only:
            sql += " WHERE dirty = 1"
        for row in self.connection.execute(sql):
            yield DocumentRecord(
                document_id=str(row["document_id"]),
                parent_tweet_id=str(row["parent_tweet_id"]),
                kind=str(row["kind"]),
                text=str(row["text"]),
                content_hash=str(row["content_hash"]),
                provenance=json.loads(row["provenance_json"]),
            )

    def mark_documents_clean(self, document_ids: list[str]) -> None:
        if not document_ids:
            return
        with self.connection:
            self.connection.executemany(
                "UPDATE documents SET dirty = 0 WHERE document_id = ?",
                [(document_id,) for document_id in document_ids],
            )
