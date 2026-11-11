# X Bookmark Memory

## 0.2.0 review candidate

This candidate is staged separately from production. See [FIXES.md](FIXES.md) for
all 17 audit IDs and remaining limits, and [bounded repair plan](docs/repair-plan.md)
for later activation, snapshot migration and selected evidence repair. None of
those real-archive operations are implied by building this source.

`recall` performs a bounded source refresh, queues missing evidence, returns a
sanitized receipt on stderr and searches available active evidence. It does not
fetch linked articles, transcribe videos or process all images implicitly. A
receipt never proves that all remote bookmarks are fresh or that an agent has
read any source. In particular, the previous remote boundary remains unknown
with the currently supported tweetxvault CLI boundary.

Use `status` for metadata without migrations; `show ID --document-id DOC
--offset N --max-chars 8000` for a bounded evidence window; and `enrich --tweet-id
ID --budget 10` for explicitly selected work. `--refresh-links` requests a new
fetch instead of using cached article text; `--retry-failed` explicitly reopens
exhausted selected jobs. Extractions stay partial unless full coverage has been
independently established. Read [evidence contract](docs/evidence-contract.md).

The schema upgrade is additive but intentionally explicit for existing archives.
Normal CLI commands refuse legacy schemas. Never run `migrate --confirm` on the
real archive until the backup, snapshot and rollback plan has been reviewed.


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

For the intended Codex workflow, stage the foreground-only CLI and personal
skill at unused candidate paths:

```sh
./scripts/install-agent.sh
./.candidate-install/bin/xbookmark doctor
```

This stages runtime, CLI links and skill under `.candidate-install/`, refuses existing targets, and installs no production entry point or background process. Commands below assume that matching candidate CLI; use its explicit path until activation is approved so an older installed `xbookmark` is not invoked by mistake.

`scripts/install-local.sh` is a compatibility entry point for the same guarded
staging installer. It no longer creates an unguarded mixed application/source
runtime. Use the staged CLI path printed by the installer; review production
activation separately.

For source development or offline imports/search only, a smaller application
virtualenv is possible. It does not configure a managed live-source runtime:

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
xbookmark sync --no-enrich
```

For agent retrieval, use the single foreground command that syncs, searches,
and exits:

```sh
xbookmark recall 'design system navigation' --limit 12
```

When the executable adapter is active, the command first runs `tweetxvault sync bookmarks` and then asks tweetxvault for its current bookmarks JSON export, normalizes it, archives the raw rows, imports existing local media when the export gives a usable path, and queues enrichment. The source checkpoint and import receipt commit with the bookmark batch. Failed import can be rerun; an upstream timeout can still leave independently committed upstream pages.

For testing or for a separately managed export file, point the adapter at JSON or JSONL:

```sh
export XBOOKMARK_TWEETXVAULT_EXPORT_PATH=/absolute/path/bookmarks.json
xbookmark sync --source tweetxvault --no-enrich
```

Upstream absence never deletes the local copy. Missing child associations become unobserved history, not verified deletion. Upstream availability is unknown unless explicitly reported.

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
now returns bounded, redacted document windows; use `--document-id`, `--offset`,
and `--max-chars` to continue a specific document. Offsets use sanitized text.
Only explicit private `show --raw` returns the full stored payload. Paths and status describe the archive, not proof that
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
xbookmark enrich --tweet-id 1234567890123456789 --budget 10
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
xbookmark enrich --tweet-id 1234567890123456789 --budget 10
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

The backup contains private SQLite/raw data, media, extracted pages, the LanceDB index when present, a redacted config copy, and SHA-256 hashes. Config redaction does not make the archive safe to share; source payloads and URLs may still be sensitive. Backup creation refuses symlinks inside archive data rather than following them outside the archive root.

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

Downloaded media is content-addressed by SHA-256. LanceDB is disposable search state and can be rebuilt explicitly with `xbookmark reindex --full --budget N` after review. The budget must cover both documents and their text chunks. No analytics or telemetry are sent by X Bookmark Memory.

More detail is in `docs/architecture.md` and `docs/superpowers/specs/2026-08-24-x-bookmark-memory-design.md`.

## Original-author follow-up replies

`xbookmark show <id>` inspects the selected post's original-author reply chain by default, using the configured tweetxvault account/browser rather than the paid X API. A configured managed source runtime runs this bounded read through its checked, model-free subprocess. It never falls back to the application runtime after an isolated read failure. A legacy direct setup can use a reader installed in its application runtime. Results are cached privately for 24 hours and indexed as an `author_thread` document attached to the bookmark. Cache reuse requires active evidence matching the current root, author and input hash. Replies are not added to bookmark membership; no whole-archive thread crawl or automatic external-link/media fetch occurs.

Use `--refresh-thread` for a fresh bounded read, `--offline` for cached evidence only, or `--no-thread` for root-only output. The same controls apply with `--evidence`. Default and compact output sanitize and window thread text; `--max-chars` independently caps the combined document text and the combined author-thread text, not the entire serialized JSON. Continue a thread document through `--document-id author-thread:<id>`, `--offset` and `--offline`. Explicit `--raw` remains private full output.

The application dependency includes `httpx[socks]`, but the separately sealed source-runtime lock currently does **not** include `socksio`. A SOCKS-configured managed source runtime therefore still needs a reviewed lock/dependency update through an approved package source. A live reader failure remains explicit (`missing_socksio`, `thread_reader_not_installed`, or `isolated_thread_read_failed`) while the archived root stays readable. Do not disable the proxy, mutate the sealed runtime in place, or bypass source verification to avoid the failure. No live SOCKS success is claimed.

Coverage is deliberately bounded: six TweetDetail requests, sixty selected posts, stable author ID, parent-linked self-replies only. Bottom cursors and terminal author replies are followed; other cursor types are reported unsupported. Quotes and disconnected author/audience branches are excluded. Inspect `status`, `stop_reason`, `cache`, `fetched_at`, `pages_fetched`, and `coverage_note`; even `observed` is not an exhaustive claim. Every selected post has its source URL, parent, links and source hash. Historical posts missing from a refresh are labeled separately. No raw response, cookies, opaque cursors or unselected audience posts are stored in the thread document.

The deterministic thread tests need only the normal runtime: `PYTHONPATH=src python tests/unit/test_author_threads.py`. They also run under the normal pytest suite.
## Checked collection-source runtime

The 0.2.0 review candidate stages a separate hash-locked base-only tweetxvault
source runtime. Its checked `-I -S -B` bootstrap verifies package/source identity,
refuses model dependencies and dispatches only bounded public CLI operations.
`XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME` selects a reviewed sidecar explicitly; the
staged install persists its chosen source path, including custom layouts. Public
source launchers enter isolation in a generated shell script before importing app code. External
executables still require a supported public no-embedding capability; pinned
0.2.5 has no such flag. `--skip-enrich` does not disable embeddings.

The source CLI, Helium registration and managed recall have synthetic integration
tests using fake HTTP/auth/storage and no model execution. Passing those tests
does not establish live or production acceptance. See [FIXES.md](FIXES.md), [source runtime contract](docs/source-runtime.md)
and the [activation plan](docs/repair-plan.md). Public evidence windows use sanitized
text offsets; article refresh attempts are reported separately from cached imports.
