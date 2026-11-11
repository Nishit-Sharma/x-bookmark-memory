from __future__ import annotations

import json
import sqlite3
import uuid
import zlib
from collections.abc import Iterator
from contextlib import nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from xbookmark.evidence import domain_matches, provenance_summary, redacted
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
        return (urlparse(url).hostname or "").lower().rstrip(".") or None if url else None
    except ValueError:
        return None


def _url_has_domain(url: str | None, domain: str) -> bool:
    host = _url_host(url)
    domain = domain.lower().rstrip(".")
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
        existed = path.exists()
        conn = sqlite3.connect(path)
        if not existed:
            path.chmod(0o600)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        db = cls(path, conn)
        conn.create_function("domain_matches", 2, domain_matches, deterministic=True)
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
        added_states = False
        for table, columns in {
            "documents": {"active": "INTEGER NOT NULL DEFAULT 1"},
            "bookmarks": {"upstream_status": "TEXT NOT NULL DEFAULT 'unknown'"},
            "bookmark_collections": {"active": "INTEGER NOT NULL DEFAULT 1"},
            "links": {
                "active": "INTEGER NOT NULL DEFAULT 1",
                "evidence_status": "TEXT NOT NULL DEFAULT 'not_attempted'",
            },
            "media": {"active": "INTEGER NOT NULL DEFAULT 1"},
        }.items():
            present = {
                str(row["name"]) for row in self.connection.execute(f"PRAGMA table_info({table})")
            }
            for column, definition in columns.items():
                if column not in present:
                    added_states = True
                    self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS document_versions (
                document_id TEXT NOT NULL, content_hash TEXT NOT NULL,
                parent_tweet_id TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
                provenance_json TEXT NOT NULL, observed_at TEXT NOT NULL,
                PRIMARY KEY(document_id, content_hash)
            );
            CREATE TABLE IF NOT EXISTS sync_receipts (
                run_id TEXT PRIMARY KEY, receipt_json TEXT NOT NULL, observed_at TEXT NOT NULL
            );
        """)
        if added_states:
            self.connection.execute("UPDATE documents SET active=0 WHERE kind != 'tweet'")
        self.connection.execute("INSERT OR REPLACE INTO schema_meta VALUES ('version', '2')")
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
            "SELECT raw_record_id, source_revision, upstream_status, conversation_id, text, "
            "author_id, "
            "canonical_url, in_reply_to_tweet_id, quoted_tweet_id FROM bookmarks WHERE "
            "tweet_id = ?",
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
            if existing is not None:
                self.connection.execute(
                    "UPDATE bookmarks SET last_seen_bookmarked_at=? WHERE tweet_id=?",
                    (now, bookmark.tweet_id),
                )
            if (
                existing is not None
                and int(existing["raw_record_id"]) == raw_record_id
                and existing["source_revision"] == bookmark.source_revision
                and existing["author_id"] == bookmark.author.author_id
                and existing["upstream_status"] == bookmark.upstream_status
                and existing["text"] == bookmark.text
                and existing["canonical_url"] == bookmark.canonical_url
                and existing["conversation_id"] == bookmark.conversation_id
                and existing["in_reply_to_tweet_id"] == bookmark.in_reply_to_tweet_id
                and existing["quoted_tweet_id"] == bookmark.quoted_tweet_id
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
            last_seen = now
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
                    conversation_id=excluded.conversation_id,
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
            conversation_id = bookmark.conversation_id or bookmark.tweet_id
            self.connection.execute(
                "UPDATE documents SET active=0 WHERE kind='thread' AND parent_tweet_id IN "
                "(SELECT tweet_id FROM bookmarks WHERE "
                "COALESCE(conversation_id,tweet_id) IN (?,?))",
                (
                    conversation_id,
                    (existing["conversation_id"] or bookmark.tweet_id)
                    if existing
                    else conversation_id,
                ),
            )
            self.connection.execute(
                "UPDATE links SET active=0 WHERE tweet_id=?", (bookmark.tweet_id,)
            )
            self.connection.execute(
                "UPDATE media SET active=0 WHERE tweet_id=?", (bookmark.tweet_id,)
            )
            self.connection.execute(
                "UPDATE documents SET active=0 WHERE parent_tweet_id=? AND kind != 'tweet'",
                (bookmark.tweet_id,),
            )
            self.connection.execute(
                "UPDATE bookmarks SET upstream_status=? WHERE tweet_id=?",
                (bookmark.upstream_status, bookmark.tweet_id),
            )
            self.connection.execute(
                "UPDATE bookmark_collections SET active=0 WHERE tweet_id=?", (bookmark.tweet_id,)
            )
            for name in bookmark.collections:
                self.connection.execute(
                    "INSERT INTO bookmark_collections (tweet_id, name) VALUES (?, ?) "
                    "ON CONFLICT(tweet_id,name) DO UPDATE SET active=1",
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
                        active=1,
                        local_relative_path=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.local_relative_path END,
                        file_sha256=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.file_sha256 END,
                        download_status=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.download_status ELSE 'pending' END,
                        ocr_text=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.ocr_text END,
                        transcript=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.transcript END,
                        vision_description=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN media.vision_description END,
                        tweet_id=excluded.tweet_id,
                        source_url=excluded.source_url,
                        media_type=excluded.media_type,
                        mime_type=excluded.mime_type,
                        width=excluded.width,
                        height=excluded.height,
                        duration_seconds=excluded.duration_seconds,
                        alt_text=COALESCE(excluded.alt_text, media.alt_text),
                        local_source_path=CASE WHEN media.source_url=excluded.source_url
                            AND (excluded.local_source_path IS NULL
                                 OR media.local_source_path IS excluded.local_source_path)
                            THEN COALESCE(excluded.local_source_path, media.local_source_path)
                            ELSE excluded.local_source_path END,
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
                    ON CONFLICT(tweet_id, original_url) DO UPDATE SET active=1
                    """,
                    (bookmark.tweet_id, link.url),
                )
            self.connection.execute(
                "UPDATE documents SET active=1 WHERE parent_tweet_id=? AND kind='linked_page'"
                " AND document_id IN (SELECT 'linked_page:' || id FROM links WHERE tweet_id=?"
                " AND active=1 AND evidence_status IN ('extracted','partial'))",
                (bookmark.tweet_id, bookmark.tweet_id),
            )
            for media in bookmark.media:
                row = self.get_media(media.media_id)
                if row and row.get("file_sha256"):
                    self.connection.execute(
                        "UPDATE documents SET active=1 WHERE document_id IN (?, ?, ?)",
                        tuple(
                            f"{kind}:{media.media_id}"
                            for kind in ("image_ocr", "image_description", "media_transcript")
                        ),
                    )
            self._remember_document(f"tweet:{bookmark.tweet_id}")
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
                    active=1,
                    text=excluded.text,
                    provenance_json=excluded.provenance_json,
                    content_hash=excluded.content_hash,
                    dirty=CASE
                        WHEN documents.content_hash != excluded.content_hash
                             OR documents.active=0 THEN 1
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
                            "evidence_status": "partial"
                            if article.get("content_text")
                            else "preview",
                            "full_source_verified": False,
                            "canonical_url": article.get("canonical_url"),
                        },
                        content_hash=article_hash,
                        commit=False,
                        preserve_observation_if_unchanged=True,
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
                "SELECT name FROM bookmark_collections WHERE tweet_id = ? AND active=1 "
                "ORDER BY name",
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
            "in_reply_to_tweet_id": row["in_reply_to_tweet_id"],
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
            "upstream_status": row["upstream_status"],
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
            media["has_error"] = bool(media.pop("error_state", None))
            media.pop("local_source_path", None)
            media.pop("local_relative_path", None)
            for field in ("ocr_text", "vision_description", "transcript"):
                media[f"has_{field}"] = bool(media.pop(field, None))
        detail["documents"] = [
            {
                "document_id": item["document_id"],
                "kind": item["kind"],
                "content_hash": item["content_hash"],
                "provenance": provenance_summary(json.loads(item["provenance_json"])),
                "active": bool(item["active"]),
            }
            for item in self.connection.execute(
                "SELECT document_id, kind, content_hash, provenance_json, active FROM documents "
                "WHERE parent_tweet_id = ? ORDER BY document_id",
                (tweet_id,),
            )
        ]
        return detail

    def search(self, query: SearchQuery, limit: int = 20) -> list[SearchResult]:
        if query.text.strip() or query.kind:
            return self._search_documents(query, limit=limit)
        clauses = ["b.is_deleted_upstream = 0"]
        params: list[Any] = []
        if query.from_username:
            clauses.append("LOWER(a.username) = LOWER(?)")
            params.append(query.from_username)
        if query.folder:
            clauses.append(
                "EXISTS (SELECT 1 FROM bookmark_collections c "
                "WHERE c.tweet_id=b.tweet_id AND c.active=1 AND LOWER(c.name)=LOWER(?))"
            )
            params.append(query.folder)
        if query.has_media:
            clauses.append(
                "EXISTS (SELECT 1 FROM media m WHERE m.tweet_id=b.tweet_id AND m.active=1)"
            )
        if query.has_link:
            clauses.append(
                "EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id AND l.active=1)"
            )
        if query.domain:
            clauses.append(
                "EXISTS (SELECT 1 FROM links l "
                "WHERE l.tweet_id=b.tweet_id AND l.active=1 AND "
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
                   (SELECT COUNT(*) FROM media m
                    WHERE m.tweet_id=b.tweet_id AND m.active=1) AS media_count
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
                "SELECT original_url, resolved_url FROM links WHERE tweet_id = ? AND active=1",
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
                    text=str(redacted(str(row["text"])))[:2000],
                    text_has_more=len(str(redacted(str(row["text"])))) > 2000,
                    author_username=str(row["username"]),
                    author_display_name=str(row["display_name"]),
                    saved_at=saved,
                    snippet=str(redacted(str(row["text"])))[:1000],
                    keyword_rank=len(output) + 1,
                    media_count=int(row["media_count"]),
                    linked_domains=domains,
                )
            )
        return output

    def _search_documents(self, query: SearchQuery, limit: int) -> list[SearchResult]:
        metadata_clauses = [
            "b.is_deleted_upstream = 0",
            "EXISTS (SELECT 1 FROM documents current_doc WHERE "
            "current_doc.document_id=f.document_id AND current_doc.active=1)",
        ]
        params: list[Any] = []
        if query.from_username:
            metadata_clauses.append("LOWER(a.username) = LOWER(?)")
            params.append(query.from_username)
        if query.folder:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM bookmark_collections c "
                "WHERE c.tweet_id=b.tweet_id AND c.active=1 AND LOWER(c.name)=LOWER(?))"
            )
            params.append(query.folder)
        if query.has_media:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM media m WHERE m.tweet_id=b.tweet_id AND m.active=1)"
            )
        if query.has_link:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id AND l.active=1)"
            )
        if query.domain:
            metadata_clauses.append(
                "EXISTS (SELECT 1 FROM links l WHERE l.tweet_id=b.tweet_id "
                "AND l.active=1 AND (url_has_domain(l.original_url, ?) "
                "OR url_has_domain(l.resolved_url, ?)))"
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
            fallback_clauses = [
                clause.replace("f.kind", "d.kind").replace("f.document_id", "d.document_id")
                for clause in fallback_clauses
            ]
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
                matched_document_id=str(row["document_id"]),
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
        matched_document_id: str | None = None,
        expected_hash: str | None = None,
    ) -> SearchResult | None:
        row = self.connection.execute(
            """
            SELECT b.tweet_id, b.canonical_url, b.text, b.first_bookmarked_at,
                   a.username, a.display_name,
                   (SELECT COUNT(*) FROM media m
                    WHERE m.tweet_id=b.tweet_id AND m.active=1) AS media_count
            FROM bookmarks b
            JOIN authors a ON a.author_id=b.author_id
            WHERE b.tweet_id = ? AND b.is_deleted_upstream = 0
            """,
            (tweet_id,),
        ).fetchone()
        if row is None:
            return None
        link_rows = self.connection.execute(
            "SELECT original_url, resolved_url FROM links WHERE tweet_id = ? AND active=1",
            (tweet_id,),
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
        evidence = None
        if matched_document_id:
            matched_document_id = matched_document_id.split("#chunk:", 1)[0]
            evidence = self.connection.execute(
                "SELECT * FROM documents WHERE document_id=? AND active=1", (matched_document_id,)
            ).fetchone()
            if evidence is not None and expected_hash and evidence["content_hash"] != expected_hash:
                return None
            if evidence is None and not matched_document_id.startswith("visual:"):
                return None
        source_text = str(evidence["text"]) if evidence else str(row["text"])
        clean_text = str(redacted(source_text))
        hint = str(redacted(snippet or "")).strip("…")
        clean_start = clean_text.find(hint) if hint else 0
        if clean_start < 0:
            raw_start = source_text.find((snippet or "").strip("…")) if snippet else 0
            clean_start = len(str(redacted(source_text[:raw_start]))) if raw_start > 0 else 0
        clean_snippet = clean_text[clean_start : clean_start + 1000]
        return SearchResult(
            matched_document_id=matched_document_id,
            content_hash=str(evidence["content_hash"]) if evidence else None,
            observed_at=str(evidence["updated_at"]) if evidence else None,
            source_url=(
                (
                    json.loads(evidence["provenance_json"]).get("resolved_url")
                    or json.loads(evidence["provenance_json"]).get("source_url")
                    or json.loads(evidence["provenance_json"]).get("canonical_url")
                )
                if evidence
                else None
            )
            or str(row["canonical_url"]),
            evidence_status=(
                json.loads(evidence["provenance_json"]).get("evidence_status", "available")
                if evidence
                else "available"
            ),
            tweet_id=str(row["tweet_id"]),
            canonical_url=str(row["canonical_url"]),
            text=str(redacted(str(row["text"])))[:2000],
            text_has_more=len(str(redacted(str(row["text"])))) > 2000,
            author_username=str(row["username"]),
            author_display_name=str(row["display_name"]),
            saved_at=saved,
            matched_document_kind=matched_document_kind,
            matched_modalities=matched_modalities,
            matched_media_id=matched_media_id,
            snippet=clean_snippet,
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
            rows = self.connection.execute(
                "SELECT * FROM links WHERE active=1 ORDER BY id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM links WHERE tweet_id = ? AND active=1 ORDER BY id", (tweet_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def list_media(self, tweet_id: str | None = None) -> list[dict[str, Any]]:
        if tweet_id is None:
            rows = self.connection.execute(
                "SELECT * FROM media WHERE active=1 ORDER BY media_id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM media WHERE tweet_id = ? AND active=1 ORDER BY media_id", (tweet_id,)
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
        preserve_observation_if_unchanged: bool = False,
    ) -> None:
        now = _utcnow()
        transaction = self.connection if commit else nullcontext()
        with transaction:
            self._remember_document(document_id)
            self.connection.execute(
                """
                INSERT INTO documents
                    (document_id, parent_tweet_id, kind, text, provenance_json, content_hash,
                     dirty, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    active=1,
                    text=excluded.text,
                    provenance_json=excluded.provenance_json,
                    content_hash=excluded.content_hash,
                    dirty=CASE
                        WHEN documents.content_hash != excluded.content_hash
                             OR documents.active=0 THEN 1
                        ELSE documents.dirty
                    END,
                    updated_at=CASE
                        WHEN ? AND documents.content_hash=excluded.content_hash
                        THEN documents.updated_at
                        ELSE excluded.updated_at
                    END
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
                    preserve_observation_if_unchanged,
                ),
            )

    def store_link_extraction(self, link_id: int, page: Any) -> None:
        with self.connection:
            self.connection.execute("UPDATE links SET active=active WHERE id=?", (link_id,))
            row = self.connection.execute(
                "SELECT tweet_id FROM links WHERE id=? AND active=1", (link_id,)
            ).fetchone()
            if row is None:
                raise ValueError("link input no longer current")
            fetched = getattr(page, "fetched_at", None) or _utcnow()
            status = getattr(page, "evidence_status", "partial")
            self.connection.execute(
                "UPDATE links SET evidence_status=?, http_status=?, crawled_at=? WHERE id=?",
                (status, page.http_status, fetched, link_id),
            )
            if status not in {"extracted", "partial"}:
                self.connection.execute(
                    "UPDATE documents SET active=0 WHERE document_id=?", (f"linked_page:{link_id}",)
                )
                return
            self.connection.execute(
                "UPDATE links SET resolved_url=?, content_type=?, title=?, author=?, "
                "publication_date=?, "
                "extracted_markdown=?, extracted_text=?, content_hash=? WHERE id=?",
                (
                    page.resolved_url,
                    page.content_type,
                    page.title,
                    page.author,
                    page.publication_date,
                    page.markdown,
                    page.text,
                    page.content_hash,
                    link_id,
                ),
            )
            self.upsert_document(
                f"linked_page:{link_id}",
                str(row["tweet_id"]),
                "linked_page",
                page.text,
                {
                    "link_id": link_id,
                    "resolved_url": page.resolved_url,
                    "evidence_status": status,
                    "fetched_at": fetched,
                    "full_source_verified": False,
                },
                page.content_hash,
                commit=False,
            )

    def store_media_asset(
        self,
        media_id: str,
        asset: Any,
        *,
        expected_source_url: str | None = None,
        expected_local_source_path: str | None = None,
        expected_file_sha256: str | None = None,
    ) -> None:
        media = self.get_media(media_id)
        if not media or not media["active"]:
            raise ValueError("media input no longer current")
        if expected_source_url is None:
            expected_source_url = str(media["source_url"])
            expected_local_source_path = media["local_source_path"]
            expected_file_sha256 = media["file_sha256"]
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE media SET local_relative_path=?, file_sha256=?, "
                "download_status='downloaded', "
                "error_state=NULL, updated_at=? WHERE media_id=? AND active=1 "
                "AND source_url=? AND local_source_path IS ? AND file_sha256 IS ?",
                (
                    asset.relative_path,
                    asset.sha256,
                    _utcnow(),
                    media_id,
                    expected_source_url,
                    expected_local_source_path,
                    expected_file_sha256,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("media changed during download; result not attached")

    def search_linked_content(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        pattern = f"%{query.lower()}%"
        rows = self.connection.execute(
            """
            SELECT d.document_id, d.parent_tweet_id, d.kind, d.text,
                   b.canonical_url, a.username
            FROM documents d
            JOIN bookmarks b ON b.tweet_id=d.parent_tweet_id
            JOIN authors a ON a.author_id=b.author_id
            WHERE d.active=1 AND d.kind = 'linked_page' AND LOWER(d.text) LIKE ?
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
        with self.connection:
            media = self.get_media(media_id)
            if media is None or not media.get("active"):
                raise ValueError("media input no longer current")
            expected = provenance.get("input_sha256")
            if expected is not None and expected != media["file_sha256"]:
                raise ValueError("media changed during processing; result not attached")
            cursor = self.connection.execute(
                f"UPDATE media SET {column} = ?, updated_at = ? "
                "WHERE media_id = ? AND active=1 AND file_sha256 IS ?",
                (text, _utcnow(), media_id, media["file_sha256"]),
            )
            if cursor.rowcount != 1:
                raise ValueError("media changed during processing")
            self.upsert_document(
                f"{kind}:{media_id}",
                str(media["tweet_id"]),
                kind,
                text,
                provenance,
                content_hash,
                commit=False,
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
        sql = "SELECT * FROM documents WHERE active=1"
        if dirty_only:
            sql += " AND dirty = 1"
        for row in self.connection.execute(sql):
            yield DocumentRecord(
                document_id=str(row["document_id"]),
                parent_tweet_id=str(row["parent_tweet_id"]),
                kind=str(row["kind"]),
                text=str(row["text"]),
                content_hash=str(row["content_hash"]),
                provenance=json.loads(row["provenance_json"]),
            )

    def mark_documents_clean(
        self, document_ids: list[str], *, expected_hashes: dict[str, str] | None = None
    ) -> None:
        if not document_ids:
            return
        if expected_hashes is not None:
            with self.connection:
                self.connection.executemany(
                    "UPDATE documents SET dirty=0 WHERE document_id=? AND content_hash=?",
                    [(document_id, expected_hashes[document_id]) for document_id in document_ids],
                )
            return
        with self.connection:
            self.connection.executemany(
                "UPDATE documents SET dirty = 0 WHERE document_id = ?",
                [(document_id,) for document_id in document_ids],
            )

    def _remember_document(self, document_id: str) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO document_versions SELECT document_id, content_hash, "
            "parent_tweet_id, kind, text, provenance_json, updated_at FROM documents WHERE "
            "document_id=?",
            (document_id,),
        )

    def evidence(
        self,
        tweet_id: str,
        *,
        offset: int = 0,
        max_chars: int = 8000,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        if offset < 0 or not 1 <= max_chars <= 32000:
            raise ValueError("invalid evidence window")
        detail = self.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        rows = self.connection.execute(
            "SELECT * FROM documents WHERE parent_tweet_id=? AND (? IS NULL OR document_id=?)"
            " ORDER BY document_id LIMIT 100",
            (tweet_id, document_id, document_id),
        ).fetchall()
        remaining = max_chars
        documents = []
        for row in rows:
            text = str(redacted(str(row["text"])))
            snippet = text[offset : offset + remaining]
            remaining -= len(snippet)
            documents.append(
                {
                    "document_id": row["document_id"],
                    "kind": row["kind"],
                    "content_hash": row["content_hash"],
                    "observed_at": row["updated_at"],
                    "active": bool(row["active"]),
                    "text": snippet,
                    "offset": offset,
                    "offset_basis": "sanitized_text",
                    "next_offset": offset + len(snippet),
                    "has_more": offset + len(snippet) < len(text),
                    "provenance": provenance_summary(json.loads(row["provenance_json"])),
                    "agent_read_status": "not_opened",
                    "full_source_verified": False,
                }
            )
        historical = self.connection.execute(
            "SELECT document_id,content_hash,kind,observed_at FROM document_versions WHERE "
            "parent_tweet_id=? ORDER BY observed_at DESC LIMIT 20",
            (tweet_id,),
        ).fetchall()
        return {
            "tweet_id": tweet_id,
            "upstream_status": detail["upstream_status"],
            "canonical_url": detail["canonical_url"],
            "relationships": {
                "conversation_id": detail.get("conversation_id"),
                "in_reply_to_tweet_id": detail.get("in_reply_to_tweet_id"),
                "quoted_tweet_id": detail.get("quoted_tweet_id"),
                "scope": "known retained IDs; related content not implied read",
            },
            "documents": documents,
            "historical_documents": [dict(row) for row in historical],
            "historical_folders": [
                row[0]
                for row in self.connection.execute(
                    "SELECT name FROM bookmark_collections WHERE tweet_id=? AND active=0 LIMIT 20",
                    (tweet_id,),
                )
            ],
            "links": [
                {
                    "id": r["id"],
                    "url": r["original_url"],
                    "evidence_status": r["evidence_status"],
                    "http_status": r["http_status"],
                    "fetched_at": r["crawled_at"],
                }
                for r in self.list_links(tweet_id)
            ],
            "media": [
                {
                    "media_id": r["media_id"],
                    "download_status": r["download_status"],
                    "transcript_status": self._media_text_status(r, "media_transcript"),
                    "ocr_status": self._media_text_status(r, "image_ocr"),
                    "local_relative_path": r["local_relative_path"],
                }
                for r in self.list_media(tweet_id)
            ],
            "source_read_status": "not_opened",
            "job_states": [
                dict(row)
                for row in self.connection.execute(
                    "SELECT kind,status,count(*) AS count FROM jobs WHERE "
                    "json_extract(payload_json, '$.tweet_id')=? GROUP BY kind,status",
                    (tweet_id,),
                )
            ],
            "history_limit": 20,
            "remote_coverage": "unknown",
        }

    def record_article_refresh_attempts(self, outcomes: dict[str, dict[str, Any]]) -> None:
        if not outcomes:
            return
        for tweet_id, outcome in outcomes.items():
            self.record_article_refresh(tweet_id, outcome)
        receipt = {
            "run_id": str(uuid.uuid4()),
            "source": "article_refresh",
            "outcomes": outcomes,
            "remote_coverage": "unknown",
            "agent_read_status": "not_opened",
        }
        self.connection.execute(
            "INSERT INTO sync_receipts VALUES (?, ?, ?)",
            (receipt["run_id"], json.dumps(receipt), _utcnow()),
        )

    def record_article_refresh(self, tweet_id: str, outcome: dict[str, Any]) -> None:
        document_id = f"x_article:{tweet_id}"
        row = self.connection.execute(
            "SELECT provenance_json FROM documents WHERE document_id=?", (document_id,)
        ).fetchone()
        if row is not None:
            self._remember_document(document_id)
            provenance = json.loads(row["provenance_json"])
            provenance["last_refresh_attempt"] = outcome
            self.connection.execute(
                "UPDATE documents SET provenance_json=? WHERE document_id=?",
                (json.dumps(provenance), document_id),
            )

    def _media_text_status(self, media: dict[str, Any], kind: str) -> str:
        row = self.connection.execute(
            "SELECT text,provenance_json FROM documents WHERE document_id=? AND active=1",
            (f"{kind}:{media['media_id']}",),
        ).fetchone()
        if row is not None:
            expected = json.loads(row["provenance_json"]).get("input_sha256")
            if expected is None or expected == media.get("file_sha256"):
                return "available" if row["text"].strip() else "empty"
        job_kind = "ocr" if kind == "image_ocr" else "transcript"
        job = self.connection.execute(
            "SELECT status FROM jobs WHERE kind=? AND json_extract(payload_json, '$.media_id')=? "
            "AND json_extract(payload_json, '$.expected_sha') IS ? ORDER BY id DESC LIMIT 1",
            (job_kind, media["media_id"], media.get("file_sha256")),
        ).fetchone()
        return (
            ("unavailable" if job["status"] == "completed" else str(job["status"]))
            if job
            else "not_attempted"
        )

    def current_visual(
        self, media_id: str | None, parent_id: str | None, digest: str | None
    ) -> bool:
        if not media_id or not parent_id or not digest:
            return False
        media = self.get_media(media_id)
        return bool(
            media
            and media["active"]
            and media["tweet_id"] == parent_id
            and media["file_sha256"] == digest
        )

    def current_document(self, document_id: str, parent_id: str | None, digest: str | None) -> bool:
        row = self.connection.execute(
            "SELECT parent_tweet_id,content_hash FROM documents WHERE document_id=? AND active=1",
            (document_id.split("#chunk:", 1)[0],),
        ).fetchone()
        return bool(
            row
            and row["parent_tweet_id"] == parent_id
            and (not digest or row["content_hash"] == digest)
        )
