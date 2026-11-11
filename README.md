# X Bookmark Memory

X Bookmark Memory turns your X bookmarks into a private archive that an agent can search on demand. It keeps the original post data, author metadata, folders, links, media references, X Article text, and enrichment results in a local SQLite database. Downloaded media is stored by SHA-256. Optional LanceDB, FastEmbed, and local Transformers indexing adds semantic retrieval without making the vector index the source of truth.

The default sync path uses [tweetxvault](https://github.com/lhl/tweetxvault). You can also import xarchive or Scrollmark JSON, or use the official X bookmarks API with your own OAuth token.

## Specs and design docs

Start with [SPECS.md](SPECS.md). It links the canonical design specification, implementation plan, architecture overview, and operations guide without duplicating them.

## What gets searchable

A bookmark can be found through text or attached static images. The archive stores each text source as a separate document with provenance:

- tweet text and X Article bodies
- known thread context
- text extracted from linked pages
- image OCR
- source image alt text and optional image descriptions
- video and audio transcripts

SQLite FTS searches all of these documents in the base install. The `search` extra adds local dense embeddings and hybrid rank fusion.

## Install it locally

Python 3.12 or newer is required.

For the intended Codex workflow, install the foreground-only CLI and personal
skill:

```sh
./scripts/install-agent.sh
xbookmark doctor
```

This installs no MCP configuration, cron job, LaunchAgent, systemd unit, Docker
service, or other background process.

From a source checkout, install the complete local setup, including semantic search, enrichment, transcription, and tweetxvault:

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

## Sync on demand with tweetxvault

Set up tweetxvault using its own authentication flow first. X Bookmark Memory does not copy tweetxvault cookies or session credentials into its archive.

Then run:

```sh
xbookmark sync --enrich-budget 100
```

For agent retrieval, use the single foreground command that syncs, searches,
and exits:

```sh
xbookmark recall 'design system navigation' --limit 12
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

`domain:` matches the URL hostname or its subdomains in either the archived
original link or an already resolved destination. It does not fetch redirects
during search. A hostname prefix, user-info field or URL inside a query string
does not count as a domain match.

With the `search` extra installed, build or refresh the local semantic index:

```sh
xbookmark reindex
xbookmark search 'ways to keep an autonomous coding agent's long term context'
xbookmark related 1234567890123456789
```

`xbookmark search` automatically queries separate BGE text and SigLIP2 visual indexes when the `search` extra is installed. It fuses ranks once per parent bookmark and reports `matched_modalities` plus the best `matched_media_id`; `--visual` gives visual rank twice the influence for layout, design, and inspiration requests. If optional search is absent or visual coverage is incomplete, text search still works.

Inspect one archived bookmark with its normalized metadata, media, links, and provenance:

```sh
xbookmark show 1234567890123456789
```

For a smaller structured evidence record:

```sh
xbookmark show 1234567890123456789 --evidence
```

This includes the canonical post, stored source revision, archived original and
resolved links, media paths/status/errors, and indexed document IDs, hashes and
provenance. It omits the raw export and extracted page/OCR/description/transcript
bodies; availability flags say whether those bodies are stored. Plain `show`
retains its full output. Paths and status describe the archive, not proof that
the file still exists or its pixels were inspected. Foreground visual indexing
covers static images; a pending video or GIF does not imply a failed photo index.
The command uses the existing archive-opening behavior and filesystem permissions.

An empty query lists newest bookmarks using the source collection order where
available. A text query ranks relevance. `saved_at`/`first_bookmarked_at` can
reflect first observation when the source supplies no bookmark timestamp;
`source_revision` is an opaque source ordering value, not a timestamp.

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

## Give an agent access without a server

`scripts/install-agent.sh` installs the `x-bookmarks` skill. Whenever you refer
to your X bookmarks, the skill runs `xbookmark recall`, inspects the best
matches with `xbookmark show`, and exits. This is the recommended path because
there is no server lifecycle or scheduled job to manage.

The canonical skill source is [`skills/x-bookmarks/SKILL.md`](skills/x-bookmarks/SKILL.md).

## Verify visual recall

After a foreground `xbookmark process-images` backfill, keep roughly 20 private
anchors in a JSONL file outside the repository:

```json
{"name":"navigation-layout","query":"layered mobile navigation layout","expected_tweet_id":"123","expected_media_id":"media-123"}
```

Run the read-only benchmark and write its report outside the repository:

```sh
xbookmark benchmark-visual /private/path/visual-anchors.jsonl --report /private/path/visual-report.json
```

It passes with at least 20 anchors, at least 80% coherent visual matches in the
top five, and no duplicate parent bookmarks.


## No background services

This project intentionally provides no scheduler installer. Sync happens only
when `sync` or `recall` is invoked. The Compose service is also one-shot:

```sh
docker compose run --rm sync
```

See `docs/operations.md` for the exact command lifecycle and backup details.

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
bash scripts/check.sh
XBOOKMARK_ALLOW_OPTIONAL_SKIPS=1 bash scripts/acceptance.sh
```

`check.sh` is intentionally strict and requires the development extras, including Ruff and mypy. The acceptance script can skip semantic-index checks only when `XBOOKMARK_ALLOW_OPTIONAL_SKIPS=1` is set.

## Storage model

SQLite is canonical. It stores bookmarks, authors, collections, links, media metadata, raw source payloads, durable jobs, source checkpoints, searchable documents, and provenance. SQLite FTS mirrors the document text for the base search path.

Downloaded media is content-addressed by SHA-256. LanceDB is disposable search state and can be rebuilt with `xbookmark reindex`. No analytics or telemetry are sent by X Bookmark Memory.

More detail is in `docs/architecture.md` and `docs/superpowers/specs/2026-08-24-x-bookmark-memory-design.md`.

## Original-author follow-up replies

`xbookmark show <id>` now inspects the selected post's original-author reply chain by default. It uses the installed tweetxvault library and the configured account/browser, not the paid X API. Results are cached privately for 24 hours and indexed as an `author_thread` document attached to the bookmark. No reply is added to the bookmark collection, no whole-archive thread sync runs, and no external links/media are fetched automatically.

Use `--refresh-thread` for a fresh bounded read, `--offline` for cached evidence only, or `--no-thread` for the old root-only output. The same options apply with `--evidence`. The optional tweetxvault package must exist in this runtime. New installations include HTTPX's SOCKS extra (`socksio`) so configured SOCKS proxies work without a separate dependency step. Older runtimes reporting `missing_socksio` need their dependencies updated through an approved package source; do not disable or change the proxy to avoid the error. Failure is reported inside `author_thread` while the root remains readable.

Coverage is deliberately bounded: six TweetDetail requests, sixty selected posts, stable author ID, parent-linked self-replies only. Bottom cursors and terminal author replies are followed; other cursor types are reported unsupported. Quotes and disconnected author/audience branches are excluded. Inspect `status`, `stop_reason`, `cache`, `fetched_at`, `pages_fetched`, and `coverage_note`; even `observed` is not an exhaustive claim. Every selected post has its source URL, parent, links and source hash. Historical posts missing from a refresh are labeled separately. No raw response, cookies, opaque cursors or unselected audience posts are stored in the thread document.

The deterministic thread tests need only the normal runtime: `PYTHONPATH=src python tests/unit/test_author_threads.py`. They also run under the normal pytest suite.
