# X bookmark memory design

## Purpose

Build a local-first archive of a user's X bookmarks that an AI agent can search as personal research memory.

The system must preserve the original bookmark data, copy media to local storage, extract useful text from linked pages and media, build keyword and semantic indexes, and expose read-only search tools over MCP. A sync job must be safe to run repeatedly.

The system must not depend on one X ingestion method. X changes its web API often. Ingestion is an adapter boundary so the rest of the product keeps working if one source breaks.

## Product boundary

The first release handles one person's X bookmarks on one machine or one private server.

It includes:

- bookmark ingestion from `tweetxvault`
- import from xarchive JSON
- import from Scrollmark JSON when the fields are available
- an optional official X API adapter
- raw source preservation
- normalized bookmark records
- local image and video storage
- linked-page extraction
- image OCR
- optional image description through a configured vision provider
- optional audio and video transcription
- dense embeddings
- keyword search
- hybrid ranking
- MCP tools for agents
- a CLI for sync, import, search, inspect, reindex, enrich, and doctor commands
- scheduled sync through cron, launchd, systemd, or a container scheduler
- export and backup commands

The first release does not include a multi-user web app, public hosting, social features, or write access to X.

## Implementation stack

Use Python 3.12.

Use these components:

- Typer for the CLI
- Pydantic v2 for domain models and settings
- SQLite for canonical metadata, job state, and provenance
- LanceDB for dense vectors and full-text search
- FastMCP from the Python MCP SDK for the agent server
- HTTPX for HTTP requests
- Trafilatura for linked-page text extraction
- Playwright only as a fallback for pages that need JavaScript
- Pillow for image metadata and format normalization
- Tesseract through `pytesseract` for local OCR when available
- faster-whisper for local audio and video transcription when enabled
- sentence-transformers through FastEmbed for local embeddings by default
- pytest for tests
- Ruff for linting and formatting
- mypy for type checking

All optional heavy features must degrade cleanly. Missing Tesseract, ffmpeg, Playwright browsers, or a vision API key must not block bookmark ingestion and search over tweet text.

## Repository layout

```text
x-bookmark-memory/
  pyproject.toml
  README.md
  .env.example
  docker-compose.yml
  Dockerfile
  src/xbookmark/
    __init__.py
    cli.py
    config.py
    paths.py
    db.py
    models.py
    provenance.py
    ingest/
      base.py
      tweetxvault.py
      xarchive.py
      scrollmark.py
      official_api.py
    media/
      downloader.py
      manifest.py
      ffmpeg.py
    enrich/
      coordinator.py
      links.py
      ocr.py
      vision.py
      transcript.py
      threads.py
    index/
      embeddings.py
      fts.py
      hybrid.py
      reindex.py
    search/
      query.py
      filters.py
      service.py
    mcp/
      server.py
      tools.py
      resources.py
    jobs/
      queue.py
      worker.py
      scheduler.py
    export/
      jsonl.py
      markdown.py
      backup.py
  tests/
    fixtures/
    unit/
    integration/
  scripts/
    install-local.sh
    install-service.sh
  docs/
    architecture.md
    operations.md
```

Keep files focused. Each module owns one boundary or one operation.

## Storage model

Use SQLite as the canonical record of what the system knows. Do not use LanceDB as the source of truth.

### `bookmarks`

Store one row per X post.

Fields:

- `tweet_id`
- `canonical_url`
- `text`
- `created_at`
- `first_bookmarked_at`
- `last_seen_bookmarked_at`
- `source_adapter`
- `source_revision`
- `language`
- `conversation_id`
- `in_reply_to_tweet_id`
- `quoted_tweet_id`
- `author_id`
- `raw_record_id`
- `is_deleted_upstream`
- `ingested_at`
- `updated_at`

### `authors`

Store:

- `author_id`
- `username`
- `display_name`
- `bio`
- `profile_url`
- `avatar_url`
- `raw_record_id`
- timestamps

### `raw_records`

Preserve the exact source payload for reproducibility.

Store:

- source adapter
- external record key
- SHA-256 content hash
- compressed JSON payload
- observed timestamp

If a source sends the same payload again, reuse the existing raw record by hash.

### `bookmark_collections`

Store bookmark folders or collections when the source exposes them.

### `media`

Store one row per image, GIF, video, or audio asset.

Fields include:

- stable media ID
- tweet ID
- source URL
- media type
- MIME type
- width and height
- duration
- local relative path
- SHA-256 file hash
- remote ETag and Last-Modified when available
- download status
- OCR text
- vision description
- transcript
- error state

Files live under a content-addressed tree:

```text
data/media/sha256/ab/cd/<full-sha256>.<ext>
```

Do not use tweet IDs as the physical file key. The content hash prevents duplicate downloads and gives backups a stable layout.

### `links`

Store every external URL found in tweet text, cards, quoted tweets, and source metadata.

Store the original URL, resolved URL, HTTP status, content type, title, author, publication date, extracted Markdown, extracted plain text, crawl time, and content hash.

### `documents`

Represent every searchable unit as a document.

Document kinds include:

- `tweet`
- `thread`
- `quoted_tweet`
- `x_article`
- `linked_page`
- `image_ocr`
- `image_description`
- `media_transcript`

Each document has a stable ID, a parent tweet ID, text, provenance, content hash, and timestamps.

### `jobs`

Store enrichment jobs with a unique operation key. The unique key makes every operation safe to retry.

Example keys:

```text
media-download:<media-id>:<source-hash>
link-extract:<url-hash>:<extractor-version>
ocr:<media-sha>:<ocr-version>
embed:<document-id>:<model-id>:<content-hash>
```

## Ingestion adapters

Every adapter implements the same interface:

```python
class BookmarkSource(Protocol):
    def iter_bookmarks(self, cursor: SourceCursor | None) -> Iterator[SourceBookmark]: ...
    def checkpoint(self) -> SourceCursor | None: ...
```

`SourceBookmark` contains normalized fields plus the untouched raw payload.

### tweetxvault adapter

Use tweetxvault as the default continuous source because it already handles authenticated X bookmark retrieval and media download behavior.

The adapter must not import tweetxvault internals that are not part of its public interface. Prefer its export or CLI boundary. If the installed version exposes only its database, isolate that compatibility code inside `ingest/tweetxvault.py` and record the supported version range.

If tweetxvault already downloaded a media file, import it into the content-addressed media store without downloading it again.

### xarchive adapter

Import xarchive JSON files. Preserve the source JSON exactly. Accept repeated imports without creating duplicates.

### Scrollmark adapter

Import Scrollmark exports when the expected fields are present. Store unknown fields in the raw payload rather than discarding them.

### official X API adapter

Keep this adapter optional. It requires the user's X developer credentials and OAuth access. The rest of the system must run without it.

## Sync behavior

`xbookmark sync` performs these steps:

1. Read the source checkpoint.
2. Fetch new or changed bookmarks.
3. Store each raw payload before normalization.
4. Upsert authors and bookmarks.
5. Upsert collections, links, quoted posts, thread references, and media metadata.
6. Queue missing enrichment work.
7. Advance the source checkpoint only after the corresponding database transaction commits.
8. Run a bounded enrichment batch unless `--no-enrich` is set.
9. Refresh search indexes for changed documents.

A failed run leaves the last committed checkpoint unchanged. Running the command again resumes without corrupting state.

Deleting or unbookmarking a post upstream must not delete the local archive. Mark `last_seen_bookmarked_at` and keep the record. A separate explicit purge command may remove local data.

## Enrichment pipeline

Enrichment is incremental and content-addressed. A worker must skip work when the input hash and processor version match an existing result.

### Linked pages

For each external URL:

1. Resolve redirects.
2. Fetch with HTTPX.
3. Reject unsafe schemes and local network addresses.
4. Extract readable text with Trafilatura.
5. If the page returns little useful text and JavaScript is likely required, optionally retry with Playwright.
6. Save plain text and Markdown.
7. Create or update a `linked_page` document.

Limit response size, redirect count, and crawl time. Never allow the crawler to reach `localhost`, RFC1918 addresses, link-local addresses, or cloud metadata endpoints.

### Images

For each image:

1. Download and hash the original file.
2. Read dimensions and image metadata.
3. Run local OCR when Tesseract is installed.
4. Optionally send the image to a configured vision provider for a factual description.
5. Store OCR and vision results as separate documents with separate provenance.

Vision enrichment must be opt-in because it can send private bookmarked media to an external model provider.

### Video and audio

For each supported video or audio file:

1. Store the original file.
2. Use ffmpeg to produce an audio stream suitable for transcription.
3. Run faster-whisper when transcription is enabled.
4. Store timestamped segments and a plain transcript.
5. Create a `media_transcript` document.

Do not transcribe files above a configurable duration or size limit unless the user overrides the limit.

### Threads and quoted posts

Store thread and quote relationships as structured links. Build a synthetic thread document by concatenating known posts in chronological order. Never overwrite the original tweet documents.

## Search index

Each searchable document gets one dense embedding and one full-text index entry.

The default embedding model runs locally through FastEmbed. Store the model ID and vector dimension with every index revision.

### Hybrid ranking

Search performs:

1. full-text retrieval
2. dense vector retrieval
3. reciprocal rank fusion
4. optional metadata boosts
5. parent-tweet deduplication

Metadata boosts may favor:

- exact username matches
- exact domains
- bookmarks saved more recently when the query requests recent material
- documents whose parent tweet has media when `has:media` is present

Do not hide the component scores. Search results return dense rank, keyword rank, fused score, and the matched document kind so an agent can judge why a result appeared.

### Query filters

Support:

- `from:<username>`
- `domain:<hostname>`
- `folder:<name>`
- `has:media`
- `has:link`
- `kind:<document-kind>`
- `after:YYYY-MM-DD`
- `before:YYYY-MM-DD`

The free-text remainder goes through hybrid search.

## MCP server

Expose read-only MCP tools.

### `search_bookmarks`

Inputs:

- query
- limit
- optional filters
- include_children flag

Return compact ranked results with tweet text, author, URL, saved date, matched document snippet, score details, media summary, and linked domains.

### `get_bookmark`

Return the complete normalized bookmark, its author, collections, links, media, quoted tweet, thread context, and provenance.

### `get_thread`

Return known posts from the same conversation in order.

### `search_authors`

Search usernames, display names, and bios.

### `search_linked_content`

Search only linked-page documents.

### `get_media_text`

Return OCR, vision description, and transcript for a media item. Do not stream binary media through MCP by default.

### `find_related`

Given a tweet ID, return semantically related bookmarks based on the tweet, child documents, and shared domains.

MCP tools never modify the archive.

## CLI

The CLI commands are:

```text
xbookmark init
xbookmark sync
xbookmark import xarchive <file>
xbookmark import scrollmark <file>
xbookmark enrich
xbookmark search <query>
xbookmark show <tweet-id>
xbookmark related <tweet-id>
xbookmark reindex
xbookmark export jsonl <path>
xbookmark export markdown <path>
xbookmark backup <path>
xbookmark restore <path>
xbookmark mcp
xbookmark doctor
```

`doctor` checks writable paths, SQLite integrity, LanceDB health, optional binaries, embedding model availability, source configuration, and MCP startup.

## Configuration

Use one TOML file plus environment variables for secrets.

Default config path:

```text
~/.config/x-bookmark-memory/config.toml
```

Default data path:

```text
~/.local/share/x-bookmark-memory/
```

Secrets such as OAuth tokens and vision-provider keys never go into SQLite, LanceDB, exports, logs, or backup manifests unless the backup explicitly includes the config directory.

Important settings include:

- active ingestion adapter
- tweetxvault executable or export path
- data directory
- enrichment concurrency
- link crawl timeout and size cap
- media download size cap
- transcription duration cap
- embedding model
- vision provider and model
- whether external vision is allowed
- log level

## Scheduling

Provide scheduling helpers rather than hiding a scheduler inside the long-running MCP process.

Recommended local schedule:

```text
xbookmark sync --enrich-budget 100
```

Run it every three hours.

Ship examples for:

- cron on Linux
- systemd timer on Linux
- launchd on macOS
- Docker Compose with a small scheduler container

The sync command uses a process lock. Concurrent sync runs exit cleanly instead of writing at the same time.

## Security and privacy

Treat the archive as private data.

Requirements:

- bind MCP transport to localhost by default
- no public HTTP server in the first release
- no analytics or telemetry
- never log OAuth tokens, cookies, signed media URLs, or full raw payloads at normal log levels
- block server-side request forgery in the linked-page crawler
- enforce response-size limits before reading full bodies
- sanitize filenames and never trust remote paths
- verify archive paths before extraction during restore
- require an explicit config option before sending media or text to an external model provider
- record which provider saw which content hash when external enrichment is enabled

## Backups

`xbookmark backup` creates a manifest plus compressed archive containing:

- SQLite database
- LanceDB directory
- media files
- extracted page cache
- configuration without secrets by default
- version metadata
- SHA-256 hashes

`restore` verifies hashes before replacing any live data. Restore into a temporary directory first, then swap directories after validation.

JSONL export is for portability, not full disaster recovery.

## Observability

Use structured local logs.

Each sync prints a summary:

```text
source fetched: 83
bookmarks inserted: 12
bookmarks updated: 4
media queued: 9
links queued: 17
enrichment completed: 21
enrichment failed: 1
documents reindexed: 38
checkpoint: ...
```

Persist job errors with an error class and retry count. `doctor` and `sync --verbose` can show details.

## Failure handling

Use bounded retries with exponential backoff for network operations.

Permanent failures such as unsupported media stay recorded and do not block the queue.

If LanceDB indexing fails after SQLite commits, mark the affected documents dirty. A later `reindex` or sync repairs them.

If enrichment fails, tweet text remains searchable.

If the active X source breaks, existing data and MCP search continue to work. The user can import a JSON export or switch adapters without rebuilding the archive.

## Testing

### Unit tests

Cover:

- normalization of every source adapter
- idempotent upserts
- content hashing
- URL safety checks
- media path construction
- query parser filters
- reciprocal rank fusion
- document generation
- job unique keys
- configuration precedence

### Integration tests

Use fixtures only. Do not call X in CI.

Cover:

- import a xarchive fixture twice and confirm no duplicates
- import changed bookmark data and confirm update behavior
- process an HTML fixture into a linked-page document
- OCR a small fixture when Tesseract is available
- transcribe a tiny audio fixture when ffmpeg and faster-whisper are available
- index documents and retrieve expected hybrid results
- start the MCP server and call every read-only tool
- simulate a failed sync before checkpoint commit and confirm safe resume
- build a backup, restore it into a temporary directory, and compare hashes

### End-to-end acceptance test

A local acceptance script must:

1. initialize a temporary archive
2. import a fixture corpus with tweets, a quoted tweet, an image, and a linked page
3. enrich the corpus
4. run a semantic query whose answer does not share exact keywords with the target tweet
5. confirm the target appears near the top
6. start MCP
7. call `search_bookmarks`
8. call `get_bookmark` on the returned result
9. verify the media and linked-page enrichment are present

## Definition of done

The build is complete when all of these statements are true:

- a new machine can install the project from the README
- `xbookmark init` creates an empty archive
- at least one real ingestion path can sync the user's bookmarks without manual data reshaping
- xarchive JSON imports work as a fallback
- repeated sync and import runs are idempotent
- tweet text, authors, links, folders, quoted posts, and media metadata survive normalization
- media files can be copied into the local content-addressed store
- linked pages can be extracted and searched
- OCR and transcription work when their local dependencies are installed
- hybrid search returns keyword and semantic matches
- the MCP server exposes the documented tools and is read-only
- the acceptance script passes
- unit and integration tests pass
- Ruff and mypy pass
- backup and restore pass a round-trip test
- Docker and local install instructions both work

## Implementation order

Build in vertical slices so each phase ends with a working system.

1. Core models, paths, SQLite, xarchive import, and exact search.
2. LanceDB embeddings and hybrid search.
3. MCP server over the working search service.
4. Media archive and linked-page enrichment.
5. OCR and transcription.
6. tweetxvault continuous-sync adapter.
7. Backup, restore, scheduler helpers, Docker, and operations docs.
8. Full acceptance test and packaging cleanup.

This order makes a useful local archive available before the fragile live-X adapter is required.
