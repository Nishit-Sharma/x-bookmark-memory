# X Bookmark Memory

X Bookmark Memory turns your X bookmarks into a private archive that an agent can search. It keeps the original post data, author metadata, folders, links, media references, X Article text, and enrichment results in a local SQLite database. Downloaded media is stored by SHA-256. Optional LanceDB and FastEmbed indexing adds semantic retrieval without making the vector index the source of truth.

The default sync path uses [tweetxvault](https://github.com/lhl/tweetxvault). You can also import xarchive or Scrollmark JSON, or use the official X bookmarks API with your own OAuth token.

## Specs and design docs

Start with [SPECS.md](SPECS.md). It links the canonical design specification, implementation plan, architecture overview, and operations guide without duplicating them.

## What gets searchable

A bookmark can be found through more than its tweet caption. The archive stores each source as a separate document with provenance:

- tweet text and X Article bodies
- known thread context
- text extracted from linked pages
- image OCR
- optional image descriptions
- video and audio transcripts

SQLite FTS searches all of these documents in the base install. The `search` extra adds local dense embeddings and hybrid rank fusion.

## Install it locally

Python 3.12 or newer is required.

From a source checkout, install the complete local setup, including semantic search, enrichment, transcription, MCP, and tweetxvault:

```sh
cd x-bookmark-memory
./scripts/install-local.sh
.venv/bin/xbookmark doctor
```

The installer creates `.venv`, installs `x-bookmark-memory[all]`, and installs tweetxvault. Tesseract and ffmpeg are system programs, so install those separately if you want OCR and transcription.

For a smaller install:

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
```

Add only what you need:

```sh
.venv/bin/pip install -e '.[search]'
.venv/bin/pip install -e '.[enrich]'
.venv/bin/pip install -e '.[transcribe]'
.venv/bin/pip install -e '.[mcp]'
```

## Import an existing export

Import xarchive JSON:

```sh
xbookmark init
xbookmark import xarchive ~/Downloads/x-bookmarks.json
```

Or import Scrollmark JSON:

```sh
xbookmark import scrollmark ~/Downloads/scrollmark.json
```

Imports are idempotent. Re-importing the same source does not create duplicate bookmarks, raw records, or child documents.

## Sync continuously with tweetxvault

Set up tweetxvault using its own authentication flow first. X Bookmark Memory does not copy tweetxvault cookies or session credentials into its archive.

Then run:

```sh
xbookmark sync --enrich-budget 100
```

When the executable adapter is active, the command first runs `tweetxvault sync bookmarks` and then asks tweetxvault for its current bookmarks JSON export, normalizes it, archives the raw rows, imports existing local media when the export gives a usable path, and queues enrichment. The source checkpoint commits with the bookmark batch, so a failed sync can be rerun safely.

For testing or for a separately managed export file, point the adapter at JSON or JSONL:

```sh
export XBOOKMARK_TWEETXVAULT_EXPORT_PATH=/absolute/path/bookmarks.json
xbookmark sync --source tweetxvault --no-enrich
```

Upstream unbookmarking never deletes the local copy. The archive is append-preserving by default.

## Use the official X API instead

Set a user OAuth 2.0 access token that can read bookmarks:

```sh
export XBOOKMARK_SOURCE_ADAPTER=official_api
export XBOOKMARK_X_API_USER_ID=123456789
export XBOOKMARK_X_API_ACCESS_TOKEN='...'
xbookmark sync
```

The official API adapter paginates through the bookmark collection and preserves the normalized result locally. It currently performs a safe full-list rescan after a completed pagination cycle because the bookmarks endpoint does not provide the same export-digest boundary used by tweetxvault.

## Search the archive

Exact full-corpus search works with the base install:

```sh
xbookmark search 'agent memory'
xbookmark search 'from:karpathy agents'
xbookmark search 'folder:AI has:media memory'
xbookmark search 'domain:github.com kind:linked_page database'
xbookmark search 'after:2026-01-01 before:2026-09-01 retrieval'
```

Supported filters are `from:`, `domain:`, `folder:`, `has:media`, `has:link`, `kind:`, `after:YYYY-MM-DD`, and `before:YYYY-MM-DD`.

With the `search` extra installed, build or refresh the local semantic index:

```sh
xbookmark reindex
xbookmark search 'ways to keep an autonomous coding agent's long term context'
xbookmark related 1234567890123456789
```

`xbookmark search` automatically uses the hybrid index when LanceDB and FastEmbed are installed. If they are absent, the same command falls back to SQLite FTS. Search results expose the matched document kind plus keyword rank, dense rank, and fused score when available.

Inspect one archived bookmark with its normalized metadata, media, links, and provenance:

```sh
xbookmark show 1234567890123456789
```

## Enrich links and media

Run a bounded batch:

```sh
xbookmark enrich --budget 100
```

Enrichment jobs are durable and idempotent. The worker can:

- download media into `media/sha256/...`
- extract readable linked-page text
- synthesize thread documents
- run Tesseract OCR on local images
- transcribe local video or audio with faster-whisper and ffmpeg
- optionally describe images with an external vision provider

Link fetching rejects localhost, private networks, link-local addresses, cloud metadata targets, unsafe schemes, and unsafe redirects. Media downloads and page crawls enforce configured byte and time limits.

### External image descriptions are opt-in

OCR and transcription stay local. Image descriptions are disabled unless you explicitly allow them:

```sh
export XBOOKMARK_ALLOW_EXTERNAL_VISION=true
export XBOOKMARK_VISION_API_KEY='...'
xbookmark enrich --budget 100
```

`OPENAI_API_KEY` can be used instead of `XBOOKMARK_VISION_API_KEY`. The archive records the provider, model, and input content hash for an external description. The implementation requests non-persistent API processing with `store: false`.

## Give an agent access through MCP

Install the `mcp` extra, then configure an MCP host to launch the command over stdio. A generic configuration looks like this:

```json
{
  "mcpServers": {
    "x-bookmarks": {
      "command": "/absolute/path/to/.venv/bin/xbookmark",
      "args": ["mcp"]
    }
  }
}
```

The server exposes only read operations:

- `search_bookmarks`
- `get_bookmark`
- `get_thread`
- `search_authors`
- `search_linked_content`
- `get_media_text`
- `find_related`

`search_bookmarks` searches child documents by default, which means an agent can recover a bookmark from OCR, a transcript, an X Article, or a crawled page even when the tweet text does not contain the query. Set `include_children=false` to restrict retrieval to tweet documents. If semantic-search packages are missing, MCP still starts with exact SQLite retrieval. `find_related` needs the semantic index.

A useful agent instruction is:

> Search my X bookmark memory before and during web research. Prefer sources I saved when they are relevant, inspect the underlying bookmark or linked content before relying on it, and tell me when a claim comes from my archive rather than the live web.

## Run sync every three hours

Linux and macOS can install the included user-level scheduler:

```sh
./scripts/install-service.sh
```

Linux uses a systemd user timer. macOS uses a LaunchAgent. Neither path requires root access.

Cron equivalent:

```cron
0 */3 * * * /absolute/path/to/xbookmark sync --enrich-budget 100
```

Docker Compose runs the same sync loop every 10,800 seconds:

```sh
docker compose up -d scheduler
```

See `docs/operations.md` for service and backup details.

## Back up and export

Create a verified disaster-recovery archive:

```sh
xbookmark backup ~/Backups/xbookmark-$(date +%F).tar.gz
```

The backup contains SQLite, media, extracted pages, the LanceDB index when present, a redacted config copy, and a manifest with SHA-256 hashes. Backup creation refuses symlinks inside archive data rather than following them outside the archive root.

Restore only after the complete archive passes path, size, and hash validation in a temporary directory:

```sh
xbookmark restore ~/Backups/xbookmark-2026-08-24.tar.gz --data-dir ~/restored-xbookmark
```

For portable data rather than disaster recovery:

```sh
xbookmark export jsonl bookmarks.jsonl
xbookmark export markdown ./bookmark-notes
```

## Configuration

The program uses `platformdirs` for the default data and config locations. On a typical Linux machine these are `~/.local/share/x-bookmark-memory/` and `~/.config/x-bookmark-memory/config.toml`. Use `XBOOKMARK_DATA_DIR` when you want an explicit archive location.

Example TOML:

```toml
source_adapter = "tweetxvault"
tweetxvault_executable = "tweetxvault"
log_level = "INFO"
enrichment_concurrency = 4
link_crawl_timeout_seconds = 15.0
link_max_bytes = 8388608
media_max_bytes = 262144000
transcription_max_seconds = 3600
embedding_model = "BAAI/bge-small-en-v1.5"
allow_external_vision = false
vision_provider = "openai"
vision_model = "gpt-5.6-luna"
```

Keep access tokens and API keys in environment variables. Do not put them in the TOML file unless you are comfortable managing that file as a secret.

## Check the installation

Run:

```sh
xbookmark doctor
```

SQLite corruption or an unusable data path is an error. Missing optional packages and programs are warnings.

For development verification:

```sh
python3 -m pytest -q
bash scripts/check.sh
XBOOKMARK_ALLOW_OPTIONAL_SKIPS=1 bash scripts/acceptance.sh
```

`check.sh` is intentionally strict and requires the development extras, including Ruff and mypy. The acceptance script can skip semantic-index and MCP-transport checks only when `XBOOKMARK_ALLOW_OPTIONAL_SKIPS=1` is set.

## Storage model

SQLite is canonical. It stores bookmarks, authors, collections, links, media metadata, raw source payloads, durable jobs, source checkpoints, searchable documents, and provenance. SQLite FTS mirrors the document text for the base search path.

Downloaded media is content-addressed by SHA-256. LanceDB is disposable search state and can be rebuilt with `xbookmark reindex`. No analytics or telemetry are sent by X Bookmark Memory.

More detail is in `docs/architecture.md` and `docs/superpowers/specs/2026-08-24-x-bookmark-memory-design.md`.
