# X Bookmark Memory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local-first archive that ingests X bookmarks, preserves raw records and media, enriches linked and media content, indexes it for keyword and semantic retrieval, and exposes read-only MCP tools for agents.

**Architecture:** SQLite is the canonical store. Source adapters normalize external bookmark formats into stable domain models, enrichment creates searchable child documents, and an index service mirrors document text into LanceDB when available. Search and MCP depend on repository interfaces rather than source-specific or index-specific implementation details, so the archive remains usable when an optional dependency or X ingestion method changes.

**Tech Stack:** Python 3.12, Typer, Pydantic v2, SQLite, LanceDB, FastEmbed, FastMCP, HTTPX, Trafilatura, Pillow, optional pytesseract, optional faster-whisper, optional Playwright, pytest, Ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-08-24-x-bookmark-memory-design.md`

## Global Constraints

- Python version is 3.12 or newer.
- SQLite is the canonical source of truth. LanceDB is derived and repairable.
- Every source payload is preserved in `raw_records` before normalization.
- Repeated imports, syncs, downloads, enrichment operations, and indexing operations are idempotent.
- Missing Tesseract, ffmpeg, faster-whisper, Playwright browsers, LanceDB, FastEmbed, or an external vision key must not block ingestion or exact SQLite search.
- External vision enrichment is opt-in and records provider provenance.
- Link crawling blocks localhost, RFC1918, link-local, loopback, and cloud metadata targets, including after redirects.
- MCP is read-only and local by default.
- Secrets never enter SQLite, LanceDB, normal logs, exports, or backup manifests.
- Restore validates paths and hashes before replacing live data.
- CI and tests use fixtures only and never call X.

---

## File map

The repository will use these focused units.

```text
pyproject.toml                         packaging, dependencies, CLI entry point, lint/type config
README.md                              install and first-run tutorial
.env.example                          secret/config examples
Dockerfile                            container image
docker-compose.yml                    MCP and scheduled sync example
src/xbookmark/config.py               TOML/env settings
src/xbookmark/paths.py                data/config path resolution
src/xbookmark/models.py               source/domain/search Pydantic models
src/xbookmark/db.py                   SQLite connection, migration, repositories
src/xbookmark/provenance.py           canonical JSON/hash helpers
src/xbookmark/ingest/base.py          BookmarkSource protocol and source cursor
src/xbookmark/ingest/xarchive.py      xarchive JSON normalization
src/xbookmark/ingest/scrollmark.py    Scrollmark JSON normalization
src/xbookmark/ingest/tweetxvault.py   tweetxvault CLI/export compatibility adapter
src/xbookmark/ingest/official_api.py  optional official X API adapter
src/xbookmark/index/fts.py            SQLite exact/FTS fallback
src/xbookmark/index/embeddings.py     FastEmbed wrapper
src/xbookmark/index/hybrid.py         LanceDB + reciprocal rank fusion
src/xbookmark/index/reindex.py        dirty-document index repair
src/xbookmark/search/filters.py       query filter parser
src/xbookmark/search/service.py       stable retrieval API
src/xbookmark/media/manifest.py       content-addressed media paths
src/xbookmark/media/downloader.py     bounded safe downloads/imports
src/xbookmark/media/ffmpeg.py         optional audio extraction
src/xbookmark/enrich/links.py         safe linked-page extraction
src/xbookmark/enrich/ocr.py           optional local OCR
src/xbookmark/enrich/vision.py        optional external vision adapter
src/xbookmark/enrich/transcript.py    optional local transcription
src/xbookmark/enrich/threads.py       synthetic thread documents
src/xbookmark/enrich/coordinator.py   idempotent enrichment dispatch
src/xbookmark/jobs/queue.py           durable unique-key job queue
src/xbookmark/jobs/worker.py          bounded retry worker
src/xbookmark/jobs/scheduler.py       process lock and schedule templates
src/xbookmark/mcp/tools.py            read-only tool functions
src/xbookmark/mcp/server.py           FastMCP registration/startup
src/xbookmark/export/jsonl.py         portable export
src/xbookmark/export/markdown.py      human-readable export
src/xbookmark/export/backup.py        hash-verified backup and restore
src/xbookmark/cli.py                  Typer command tree
scripts/acceptance.sh                 end-to-end fixture acceptance test
scripts/install-local.sh              local install helper
scripts/install-service.sh            cron/launchd/systemd examples
tests/fixtures/xarchive.json          representative bookmark corpus
tests/fixtures/scrollmark.json        Scrollmark corpus
tests/fixtures/page.html              linked-page extraction fixture
tests/unit/*                          deterministic unit tests
tests/integration/*                   archive/search/MCP/backup tests
```

---

### Task 1: Core archive, configuration, xarchive import, and exact search

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `src/xbookmark/__init__.py`
- Create: `src/xbookmark/config.py`
- Create: `src/xbookmark/paths.py`
- Create: `src/xbookmark/models.py`
- Create: `src/xbookmark/provenance.py`
- Create: `src/xbookmark/db.py`
- Create: `src/xbookmark/ingest/__init__.py`
- Create: `src/xbookmark/ingest/base.py`
- Create: `src/xbookmark/ingest/xarchive.py`
- Create: `src/xbookmark/index/__init__.py`
- Create: `src/xbookmark/index/fts.py`
- Create: `src/xbookmark/search/__init__.py`
- Create: `src/xbookmark/search/filters.py`
- Create: `src/xbookmark/search/service.py`
- Create: `src/xbookmark/cli.py`
- Create: `tests/fixtures/xarchive.json`
- Create: `tests/unit/test_config.py`
- Create: `tests/unit/test_provenance.py`
- Create: `tests/unit/test_query_filters.py`
- Create: `tests/integration/test_xarchive_import.py`

**Interfaces:**
- Produces `Settings`, `ArchivePaths`, `SourceBookmark`, `SourceAuthor`, `SourceMedia`, `SourceLink`, `SearchQuery`, `SearchResult`.
- Produces `ArchiveDB.open(path: Path) -> ArchiveDB` and transaction-safe `upsert_source_bookmark(bookmark: SourceBookmark) -> UpsertResult`.
- Produces `parse_query(raw: str) -> SearchQuery`.
- Produces `SearchService.search(query: str, limit: int = 20) -> list[SearchResult]` with SQLite FTS/exact fallback.
- Produces `XArchiveSource(path: Path).iter_bookmarks(cursor=None)`.

- [ ] **Step 1: Write failing configuration, hashing, filter, and import tests**

```python
# tests/unit/test_query_filters.py
from xbookmark.search.filters import parse_query


def test_parse_query_extracts_filters_and_free_text() -> None:
    parsed = parse_query('agent memory from:karpathy domain:github.com has:media after:2025-01-01')
    assert parsed.text == 'agent memory'
    assert parsed.from_username == 'karpathy'
    assert parsed.domain == 'github.com'
    assert parsed.has_media is True
    assert parsed.after.isoformat() == '2025-01-01'
```

```python
# tests/integration/test_xarchive_import.py
from pathlib import Path
from xbookmark.db import ArchiveDB
from xbookmark.ingest.xarchive import XArchiveSource


def test_xarchive_import_is_idempotent(tmp_path: Path, fixture_dir: Path) -> None:
    db = ArchiveDB.open(tmp_path / 'archive.sqlite3')
    source = XArchiveSource(fixture_dir / 'xarchive.json')
    for _ in range(2):
        for bookmark in source.iter_bookmarks(None):
            db.upsert_source_bookmark(bookmark)
    assert db.count('bookmarks') == 3
    assert db.count('raw_records') == 3
    assert db.count('authors') == 2
```

- [ ] **Step 2: Run the focused tests and verify they fail because the package does not exist**

Run:

```bash
python -m pytest tests/unit/test_query_filters.py tests/integration/test_xarchive_import.py -q
```

Expected: import failures for `xbookmark`.

- [ ] **Step 3: Add packaging and minimal dependencies**

`pyproject.toml` must define:

```toml
[project]
name = "x-bookmark-memory"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "httpx>=0.27,<1",
  "pydantic>=2.8,<3",
  "typer>=0.12,<1",
  "platformdirs>=4.2,<5",
]

[project.optional-dependencies]
search = ["lancedb>=0.17,<1", "fastembed>=0.4,<1"]
enrich = ["trafilatura>=1.12,<3", "pillow>=10,<12", "pytesseract>=0.3,<1"]
transcribe = ["faster-whisper>=1,<2"]
mcp = ["mcp>=1.10,<2"]
dev = ["pytest>=8,<9", "pytest-asyncio>=0.24,<1", "ruff>=0.8,<1", "mypy>=1.13,<2"]

[project.scripts]
xbookmark = "xbookmark.cli:app"
```

- [ ] **Step 4: Implement domain models and stable content hashing**

Use immutable normalized source models. Preserve `raw_payload: dict[str, Any]` on every `SourceBookmark`.

```python
class SourceBookmark(BaseModel):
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
```

`canonical_json_hash(value)` must sort keys, use UTF-8, compact separators, and SHA-256.

- [ ] **Step 5: Implement SQLite schema and idempotent upserts**

`ArchiveDB.open()` enables foreign keys and WAL. `migrate()` creates `raw_records`, `authors`, `bookmarks`, `bookmark_collections`, `media`, `links`, `documents`, `jobs`, `source_checkpoints`, and `schema_meta` plus FTS5 tables for tweet/document text.

The transaction order inside `upsert_source_bookmark()` is raw record, author, bookmark, collections/media/links, tweet document, then commit.

- [ ] **Step 6: Implement xarchive normalization and fixture**

Support common xarchive keys such as `id`, `id_str`, `full_text`, `text`, `user`, `author`, `media`, `extended_entities`, `urls`, `entities`, `bookmarkFolder`, and `folders`. Unknown fields stay in `raw_payload`.

- [ ] **Step 7: Implement query parsing and SQLite fallback search**

Filter tokens are removed from free text and mapped to `SearchQuery`. Unknown `key:value` text stays as free text instead of being silently discarded.

- [ ] **Step 8: Implement CLI commands for `init`, `import xarchive`, `search`, and `show`**

The command layer calls source/repository/service interfaces only. It must not contain SQL or xarchive field mapping.

- [ ] **Step 9: Run Task 1 tests, Ruff, and mypy**

Run:

```bash
python -m pytest tests/unit/test_config.py tests/unit/test_provenance.py tests/unit/test_query_filters.py tests/integration/test_xarchive_import.py -q
ruff check src tests
mypy src/xbookmark
```

Expected: all pass.

- [ ] **Step 10: Commit Task 1**

```bash
git add pyproject.toml .env.example src tests/fixtures/xarchive.json tests/unit tests/integration/test_xarchive_import.py
git commit -m "feat: add core bookmark archive"
```

---

### Task 2: Semantic indexing and hybrid retrieval

**Files:**
- Create: `src/xbookmark/index/embeddings.py`
- Create: `src/xbookmark/index/hybrid.py`
- Create: `src/xbookmark/index/reindex.py`
- Modify: `src/xbookmark/db.py`
- Modify: `src/xbookmark/search/service.py`
- Modify: `src/xbookmark/cli.py`
- Create: `tests/unit/test_rrf.py`
- Create: `tests/integration/test_hybrid_search.py`

**Interfaces:**
- Consumes `ArchiveDB.iter_dirty_documents()` and `SearchQuery`.
- Produces `EmbeddingProvider.embed(texts: Sequence[str]) -> list[list[float]]`.
- Produces `HybridIndex.index_documents(documents: Sequence[DocumentRecord]) -> int`.
- Produces `HybridIndex.search(query: SearchQuery, limit: int) -> list[IndexHit]`.
- Produces `reciprocal_rank_fusion(keyword: Sequence[IndexHit], dense: Sequence[IndexHit], k: int = 60) -> list[IndexHit]`.

- [ ] **Step 1: Write failing RRF and semantic retrieval tests**

```python
def test_rrf_preserves_component_ranks() -> None:
    fused = reciprocal_rank_fusion(
        keyword=[IndexHit('a', keyword_rank=1), IndexHit('b', keyword_rank=2)],
        dense=[IndexHit('b', dense_rank=1), IndexHit('c', dense_rank=2)],
    )
    assert fused[0].document_id == 'b'
    assert fused[0].keyword_rank == 2
    assert fused[0].dense_rank == 1
```

The integration fixture must query a semantic synonym that does not occur verbatim in the target tweet.

- [ ] **Step 2: Run focused tests and verify failure**

```bash
python -m pytest tests/unit/test_rrf.py tests/integration/test_hybrid_search.py -q
```

- [ ] **Step 3: Implement FastEmbed behind `EmbeddingProvider`**

Lazy-import FastEmbed. When unavailable, raise `OptionalFeatureUnavailable('semantic search', extra='search')`; do not break SQLite search.

- [ ] **Step 4: Implement LanceDB mirror and index metadata**

Store `document_id`, `parent_tweet_id`, `kind`, `text`, `content_hash`, `model_id`, `vector`, and filterable metadata. Reindex only dirty or mismatched hashes/model IDs.

- [ ] **Step 5: Implement RRF and metadata filtering**

Return fused score plus component ranks. Parent-tweet deduplication keeps the highest fused child hit and retains the matched document kind/snippet.

- [ ] **Step 6: Update `SearchService` to use hybrid search when available and SQLite fallback otherwise**

No caller changes. The same `SearchResult` type is returned in both modes.

- [ ] **Step 7: Add `xbookmark reindex` and `xbookmark related`**

`related <tweet-id>` embeds the tweet plus searchable child text and returns other parent tweets by dense similarity.

- [ ] **Step 8: Verify Task 2**

```bash
python -m pytest tests/unit/test_rrf.py tests/integration/test_hybrid_search.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 9: Commit Task 2**

```bash
git add src/xbookmark/index src/xbookmark/search src/xbookmark/cli.py src/xbookmark/db.py tests/unit/test_rrf.py tests/integration/test_hybrid_search.py
git commit -m "feat: add hybrid bookmark search"
```

---

### Task 3: Read-only MCP agent interface

**Files:**
- Create: `src/xbookmark/mcp/__init__.py`
- Create: `src/xbookmark/mcp/tools.py`
- Create: `src/xbookmark/mcp/resources.py`
- Create: `src/xbookmark/mcp/server.py`
- Modify: `src/xbookmark/search/service.py`
- Modify: `src/xbookmark/cli.py`
- Create: `tests/integration/test_mcp_tools.py`

**Interfaces:**
- Produces plain Python tool functions `search_bookmarks`, `get_bookmark`, `get_thread`, `search_authors`, `search_linked_content`, `get_media_text`, and `find_related`.
- Produces `create_mcp_server(settings: Settings) -> FastMCP`.
- MCP functions return JSON-serializable Pydantic models and never expose mutation repositories.

- [ ] **Step 1: Write failing direct-tool tests**

```python
def test_search_and_get_bookmark_are_read_only(seed_archive: ArchiveDB) -> None:
    tools = BookmarkTools.from_db(seed_archive)
    results = tools.search_bookmarks('agent memory', limit=5)
    detail = tools.get_bookmark(results[0].tweet_id)
    assert detail.tweet_id == results[0].tweet_id
    assert not hasattr(tools, 'delete_bookmark')
    assert not hasattr(tools, 'sync')
```

- [ ] **Step 2: Implement tool service independent of MCP transport**

Keep FastMCP registration in `server.py`; `tools.py` is directly testable without a subprocess or network transport.

- [ ] **Step 3: Register documented MCP tools**

Use stdio by default. If HTTP transport is exposed by the installed MCP SDK, bind to `127.0.0.1` unless the user explicitly configures another address.

- [ ] **Step 4: Add `xbookmark mcp`**

The command initializes the archive read-only services and starts FastMCP.

- [ ] **Step 5: Verify Task 3**

```bash
python -m pytest tests/integration/test_mcp_tools.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 6: Commit Task 3**

```bash
git add src/xbookmark/mcp src/xbookmark/search/service.py src/xbookmark/cli.py tests/integration/test_mcp_tools.py
git commit -m "feat: expose bookmark memory over mcp"
```

---

### Task 4: Media archive, safe link crawling, and durable enrichment jobs

**Files:**
- Create: `src/xbookmark/media/__init__.py`
- Create: `src/xbookmark/media/manifest.py`
- Create: `src/xbookmark/media/downloader.py`
- Create: `src/xbookmark/enrich/__init__.py`
- Create: `src/xbookmark/enrich/links.py`
- Create: `src/xbookmark/enrich/threads.py`
- Create: `src/xbookmark/enrich/coordinator.py`
- Create: `src/xbookmark/jobs/__init__.py`
- Create: `src/xbookmark/jobs/queue.py`
- Create: `src/xbookmark/jobs/worker.py`
- Modify: `src/xbookmark/db.py`
- Modify: `src/xbookmark/cli.py`
- Create: `tests/unit/test_media_manifest.py`
- Create: `tests/unit/test_url_safety.py`
- Create: `tests/unit/test_job_keys.py`
- Create: `tests/integration/test_link_enrichment.py`
- Create: `tests/fixtures/page.html`

**Interfaces:**
- Produces `content_path(data_dir: Path, sha256: str, extension: str) -> Path`.
- Produces `assert_public_http_url(url: str, resolver: Resolver = socket_resolver) -> None`.
- Produces `LinkExtractor.extract(url: str) -> ExtractedPage` with size/time/redirect caps.
- Produces `JobQueue.enqueue(operation_key: str, kind: str, payload: dict[str, Any]) -> bool` and retry-safe claim/complete/fail methods.
- Produces `EnrichmentCoordinator.enqueue_for_bookmark(tweet_id: str) -> int`.

- [ ] **Step 1: Write failing content-addressing, SSRF, unique-job, and fixture extraction tests**

```python
@pytest.mark.parametrize('url', [
    'http://127.0.0.1/a',
    'http://localhost/a',
    'http://169.254.169.254/latest/meta-data/',
    'http://10.0.0.2/a',
    'file:///etc/passwd',
])
def test_private_targets_are_rejected(url: str) -> None:
    with pytest.raises(UnsafeURL):
        assert_public_http_url(url)
```

- [ ] **Step 2: Implement content-addressed media import/download**

Stream responses to a temporary file with a byte limit, hash while streaming, then atomically move to `media/sha256/ab/cd/<hash>.<ext>`. Never derive a local filename from a remote path.

- [ ] **Step 3: Implement URL safety before every request and redirect**

Resolve hostnames and reject any address where `ipaddress.ip_address(address)` is private, loopback, link-local, multicast, reserved, unspecified, or not globally routable.

- [ ] **Step 4: Implement Trafilatura linked-page extraction with optional Playwright fallback hook**

The default tests use only the local fixture bytes and do not require Playwright.

- [ ] **Step 5: Implement durable job queue and bounded retry worker**

Unique `operation_key` enforces idempotency. Network retry uses exponential backoff with a maximum attempt count stored in the job row.

- [ ] **Step 6: Implement thread document synthesis**

Known conversation posts sort by `created_at`, preserve individual tweet documents, and update a separate `thread` document hash.

- [ ] **Step 7: Add `xbookmark enrich`**

Support `--budget N`; one run claims at most N jobs.

- [ ] **Step 8: Verify Task 4**

```bash
python -m pytest tests/unit/test_media_manifest.py tests/unit/test_url_safety.py tests/unit/test_job_keys.py tests/integration/test_link_enrichment.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 9: Commit Task 4**

```bash
git add src/xbookmark/media src/xbookmark/enrich src/xbookmark/jobs src/xbookmark/db.py src/xbookmark/cli.py tests
git commit -m "feat: archive media and enrich linked content"
```

---

### Task 5: OCR, optional vision descriptions, and transcription

**Files:**
- Create: `src/xbookmark/media/ffmpeg.py`
- Create: `src/xbookmark/enrich/ocr.py`
- Create: `src/xbookmark/enrich/vision.py`
- Create: `src/xbookmark/enrich/transcript.py`
- Modify: `src/xbookmark/enrich/coordinator.py`
- Modify: `src/xbookmark/config.py`
- Create: `tests/unit/test_optional_enrichment.py`
- Create: `tests/integration/test_media_text_documents.py`

**Interfaces:**
- Produces `OCRProcessor.process(path: Path) -> OCRResult`.
- Produces `VisionProcessor.describe(path: Path, sha256: str) -> VisionResult` and refuses to run unless `allow_external_vision = true`.
- Produces `Transcriber.transcribe(path: Path) -> TranscriptResult` with timestamped segments.
- Produces clear `OptionalFeatureUnavailable` results for missing binaries/packages.

- [ ] **Step 1: Write failing optional-feature and provenance tests**

Tests monkeypatch binary/package discovery so CI does not require Tesseract, ffmpeg, or faster-whisper.

- [ ] **Step 2: Implement Tesseract OCR wrapper**

Store OCR as an `image_ocr` child document with processor version and content hash.

- [ ] **Step 3: Implement external vision protocol and privacy gate**

The provider receives bytes only when opt-in is enabled. Persist provider name, model, and input content hash, never the API key.

- [ ] **Step 4: Implement ffmpeg audio extraction and faster-whisper wrapper**

Reject media beyond configured byte/duration caps before model load. Store timestamped segments plus a plain transcript document.

- [ ] **Step 5: Wire processors into `EnrichmentCoordinator`**

Each operation key includes media SHA plus processor/model version so unchanged content is skipped.

- [ ] **Step 6: Verify Task 5**

```bash
python -m pytest tests/unit/test_optional_enrichment.py tests/integration/test_media_text_documents.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 7: Commit Task 5**

```bash
git add src/xbookmark/media/ffmpeg.py src/xbookmark/enrich src/xbookmark/config.py tests/unit/test_optional_enrichment.py tests/integration/test_media_text_documents.py
git commit -m "feat: enrich bookmarked media text"
```

---

### Task 6: Scrollmark, tweetxvault continuous sync, and optional official X API

**Files:**
- Create: `src/xbookmark/ingest/scrollmark.py`
- Create: `src/xbookmark/ingest/tweetxvault.py`
- Create: `src/xbookmark/ingest/official_api.py`
- Modify: `src/xbookmark/ingest/base.py`
- Modify: `src/xbookmark/db.py`
- Modify: `src/xbookmark/cli.py`
- Create: `tests/fixtures/scrollmark.json`
- Create: `tests/unit/test_scrollmark_adapter.py`
- Create: `tests/unit/test_tweetxvault_adapter.py`
- Create: `tests/integration/test_sync_resume.py`

**Interfaces:**
- Every live adapter implements `iter_bookmarks(cursor: SourceCursor | None) -> Iterator[SourceBookmark]` and `checkpoint() -> SourceCursor | None`.
- Produces `SyncService.run(source: BookmarkSource, enrich_budget: int, enrich: bool) -> SyncSummary`.
- Source checkpoint advances only in the same committed transaction that finishes the corresponding batch.

- [ ] **Step 1: Write failing adapter normalization and failed-checkpoint tests**

The resume test injects a failure after bookmark upsert but before checkpoint commit, reopens the database, reruns sync, and asserts one bookmark plus the correct final checkpoint.

- [ ] **Step 2: Implement Scrollmark JSON adapter**

Accept field variants and preserve unknown fields in the raw payload.

- [ ] **Step 3: Implement tweetxvault adapter through a stable boundary**

Support one of two configured modes: a JSON/JSONL export path or a configured `tweetxvault` executable that emits JSON. Shell execution uses an argument list with no shell interpolation. If a record references an existing downloaded media path, import that file into the content-addressed media store instead of downloading it again.

- [ ] **Step 4: Implement optional official X API adapter**

Use HTTPX and user OAuth credentials from environment-backed settings. Keep dependency-free from the rest of the archive.

- [ ] **Step 5: Implement `SyncService` checkpoint transaction semantics and process lock**

A concurrent sync exits with a clear non-error "already running" status. Upstream disappearance never deletes local rows.

- [ ] **Step 6: Add CLI commands `sync`, `import scrollmark`, and source selection**

`sync --no-enrich` skips enrichment; `sync --enrich-budget 100` bounds post-sync work.

- [ ] **Step 7: Verify Task 6**

```bash
python -m pytest tests/unit/test_scrollmark_adapter.py tests/unit/test_tweetxvault_adapter.py tests/integration/test_sync_resume.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 8: Commit Task 6**

```bash
git add src/xbookmark/ingest src/xbookmark/db.py src/xbookmark/cli.py tests/fixtures/scrollmark.json tests/unit/test_scrollmark_adapter.py tests/unit/test_tweetxvault_adapter.py tests/integration/test_sync_resume.py
git commit -m "feat: add continuous bookmark sync adapters"
```

---

### Task 7: Export, verified backup/restore, doctor, scheduling, and containers

**Files:**
- Create: `src/xbookmark/export/__init__.py`
- Create: `src/xbookmark/export/jsonl.py`
- Create: `src/xbookmark/export/markdown.py`
- Create: `src/xbookmark/export/backup.py`
- Create: `src/xbookmark/jobs/scheduler.py`
- Modify: `src/xbookmark/cli.py`
- Create: `Dockerfile`
- Create: `docker-compose.yml`
- Create: `scripts/install-local.sh`
- Create: `scripts/install-service.sh`
- Create: `docs/architecture.md`
- Create: `docs/operations.md`
- Create: `tests/integration/test_backup_restore.py`
- Create: `tests/integration/test_doctor.py`

**Interfaces:**
- Produces `export_jsonl(db, path)`, `export_markdown(db, directory)`.
- Produces `create_backup(paths, destination, include_secrets=False) -> BackupManifest`.
- Produces `restore_backup(archive, destination_root) -> None` with pre-swap hash/path validation.
- Produces `Doctor.run() -> list[CheckResult]` covering SQLite, paths, optional binaries, search index, source config, and MCP import/startup.

- [ ] **Step 1: Write failing backup round-trip and doctor tests**

The restore test compares SHA-256 values of canonical database/media fixture files after restoring into a separate temporary root.

- [ ] **Step 2: Implement JSONL and Markdown export**

Exports include normalized provenance but exclude secrets and signed transient media URLs where a stable local media path exists.

- [ ] **Step 3: Implement manifest-based backup**

Create archive in a temporary location. Manifest entries contain relative path, size, and SHA-256. Include config with secret fields removed unless explicitly requested.

- [ ] **Step 4: Implement safe restore**

Reject absolute paths, `..` traversal, symlinks escaping the extraction root, unexpected manifest entries, and hash mismatches. Validate the complete temporary restore before swapping destination directories.

- [ ] **Step 5: Implement doctor and schedule templates**

Generate examples for cron every three hours, systemd timer, and macOS launchd. `doctor` reports missing optional tools as warnings, not archive failures.

- [ ] **Step 6: Add CLI export/backup/restore/doctor commands**

Match the command names in the design spec.

- [ ] **Step 7: Add Docker image and Compose example**

Mount config/data as volumes. MCP uses stdio or localhost-only transport. Scheduler invokes `xbookmark sync --enrich-budget 100` every three hours rather than embedding scheduling inside MCP.

- [ ] **Step 8: Verify Task 7**

```bash
python -m pytest tests/integration/test_backup_restore.py tests/integration/test_doctor.py -q
ruff check src tests
mypy src/xbookmark
```

- [ ] **Step 9: Commit Task 7**

```bash
git add src/xbookmark/export src/xbookmark/jobs/scheduler.py src/xbookmark/cli.py Dockerfile docker-compose.yml scripts docs tests/integration/test_backup_restore.py tests/integration/test_doctor.py
git commit -m "feat: add backup and operations tooling"
```

---

### Task 8: Full acceptance path, documentation, and release verification

**Files:**
- Create: `scripts/acceptance.sh`
- Modify: `README.md`
- Modify: `pyproject.toml`
- Modify: tests as needed only to reflect the implemented public API

**Interfaces:**
- Acceptance script uses only documented CLI commands and fixture data.
- README provides local install, optional extras, first import, search, enrichment, MCP configuration, tweetxvault sync, scheduling, backup, and privacy guidance.

- [ ] **Step 1: Write the acceptance script before final cleanup**

`scripts/acceptance.sh` must create a temporary config/data root, initialize it, import the xarchive fixture, enrich the local linked-page fixture, reindex, perform exact and semantic searches, verify the expected target, exercise MCP tool functions, create a backup, restore it to a second root, and run doctor.

- [ ] **Step 2: Run the acceptance script and capture any failures**

```bash
bash scripts/acceptance.sh
```

Expected at first: failure only where documentation/packaging wiring remains incomplete.

- [ ] **Step 3: Finish README and packaging metadata**

Document the minimal install separately from optional semantic/MCP/media extras. State clearly that vision uploads are disabled by default and tweetxvault authentication is managed by tweetxvault, not stored by this project.

- [ ] **Step 4: Run the entire test and static-check suite**

```bash
python -m pytest -q
ruff check src tests
ruff format --check src tests
mypy src/xbookmark
bash scripts/acceptance.sh
```

Expected: all commands pass.

- [ ] **Step 5: Build the package**

```bash
python -m pip install build
python -m build
```

Expected: wheel and source distribution are created in `dist/` without packaging warnings that affect installation.

- [ ] **Step 6: Smoke-test installation in a clean virtual environment**

```bash
python -m venv /tmp/xbookmark-smoke
/tmp/xbookmark-smoke/bin/pip install dist/*.whl
/tmp/xbookmark-smoke/bin/xbookmark --help
```

Expected: CLI help lists `init`, `sync`, `import`, `enrich`, `search`, `show`, `related`, `reindex`, `export`, `backup`, `restore`, `mcp`, and `doctor`.

- [ ] **Step 7: Commit Task 8**

```bash
git add README.md pyproject.toml scripts/acceptance.sh
git commit -m "docs: finish bookmark memory release"
```

---

## Plan self-review results

- Spec coverage: all eight implementation-order phases map one-to-one to Tasks 1 through 8. Security, privacy, retry, checkpoint, backup, scheduling, optional-dependency, CLI, MCP, and acceptance requirements have explicit implementation and verification steps.
- Placeholder scan: the plan contains no implementation placeholders. Optional functionality is represented by explicit adapters and failure behavior rather than deferred work.
- Type consistency: source adapters return `SourceBookmark`; archive writes go through `ArchiveDB`; search callers consume `SearchService`; MCP consumes read-only search/detail services; enrichment operates through durable jobs and writes canonical SQLite documents before indexing.
