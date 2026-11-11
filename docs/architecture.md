# Architecture

X Bookmark Memory keeps the durable archive separate from X-specific ingestion and optional search infrastructure.

## Data flow

1. A source adapter produces normalized `SourceBookmark` records. The default adapter asks `tweetxvault` for its current JSON export. Scrollmark, xarchive, and the official X API use the same boundary.
2. `ArchiveDB` stores normalized records and compressed raw source payloads in SQLite. Sync writes and its source checkpoint commit together.
3. `EnrichmentCoordinator` queues media downloads, linked-page extraction, thread documents, OCR, image descriptions, and transcripts. Job keys include input identity and processor version, so reruns do not duplicate work.
4. Every searchable unit becomes a row in `documents`. Tweet text, linked pages, threads, OCR, vision descriptions, and transcripts remain separate documents with provenance.
5. `ReindexService` sends dirty text documents to the optional BGE LanceDB index. Static images retain one SigLIP2 vector each in a separate disposable table. Search uses the best image per bookmark and fuses text and visual ranks at the parent boundary; the map uses a normalized image centroid and emits one point per bookmark.
6. The `x-bookmarks` skill invokes `xbookmark recall` for a foreground sync and query, then exits.

## Storage

SQLite owns metadata, raw records, source checkpoints, jobs, and document provenance. Media uses SHA-256 content addresses under `media/sha256/`. Both LanceDB tables are disposable search state: 384-dimensional BGE text vectors stay separate from 768-dimensional `google/siglip2-base-patch16-224` image vectors and can be rebuilt from SQLite plus local media.

This division matters when X changes. Replacing an ingestion adapter does not change the archive schema or agent API. Losing LanceDB does not lose bookmarks. An enrichment failure does not block ingestion.

## Privacy boundaries

Local OCR and transcription do not send bookmark content to an external service. External image description is disabled by default and requires `allow_external_vision = true` plus an API key supplied through the environment. The archive records the provider, model, and input content hash for external descriptions.

Linked-page and media fetchers reject non-public targets and enforce size limits. The agent workflow starts no server or scheduler. Backups redact config keys that look like credentials unless `--include-secrets` is explicitly supplied.

## Candidate evidence and derivation contract

Schema 2 adds active/unobserved child state, document revision metadata and sync
receipts. It never purges source history. Queued media carries expected source
identity; downloaded/processed results compare canonical input identity before
attachment. Derived threads read known members under a writer transaction.
Search and map validate canonical hashes before accepting disposable index rows.
Long text is chunked for indexing and reassembled at the parent boundary.
Bounded jobs, bounded vector work and bounded output are separate limits.
Extraction, local index coverage, remote traversal and agent inspection are
separate facts; see `evidence-contract.md`.
