# Architecture

X Bookmark Memory keeps the durable archive separate from X-specific ingestion and optional search infrastructure.

## Data flow

1. A source adapter produces normalized `SourceBookmark` records. The default adapter asks `tweetxvault` for its current JSON export. Scrollmark, xarchive, and the official X API use the same boundary.
2. `ArchiveDB` stores normalized records and compressed raw source payloads in SQLite. Sync writes and its source checkpoint commit together.
3. `EnrichmentCoordinator` queues media downloads, linked-page extraction, thread documents, OCR, image descriptions, and transcripts. Job keys include input identity and processor version, so reruns do not duplicate work.
4. Every searchable unit becomes a row in `documents`. Tweet text, linked pages, threads, OCR, vision descriptions, and transcripts remain separate documents with provenance.
5. `ReindexService` sends dirty documents to the optional LanceDB index. FastEmbed provides local dense vectors. Search fuses keyword and dense ranks while SQLite remains canonical.
6. `BookmarkTools` exposes read-only retrieval methods through MCP. The MCP process has no archive mutation tools.

## Storage

SQLite owns metadata, raw records, source checkpoints, jobs, and document provenance. Media uses SHA-256 content addresses under `media/sha256/`. LanceDB is disposable search state. You can rebuild it from SQLite.

This division matters when X changes. Replacing an ingestion adapter does not change the archive schema or agent API. Losing LanceDB does not lose bookmarks. An enrichment failure does not block ingestion.

## Privacy boundaries

Local OCR and transcription do not send bookmark content to an external service. External image description is disabled by default and requires `allow_external_vision = true` plus an API key supplied through the environment. The archive records the provider, model, and input content hash for external descriptions.

Linked-page and media fetchers reject non-public targets and enforce size limits. MCP has no public HTTP transport in the first release. Backups redact config keys that look like credentials unless `--include-secrets` is explicitly supplied.
