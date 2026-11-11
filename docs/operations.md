# Candidate operations

Production activation and real-data repair are not performed by the candidate installer.
Read [repair-plan.md](repair-plan.md) and [evidence-contract.md](evidence-contract.md) first.

## Run a sync

Use the default `tweetxvault` adapter:

```sh
xbookmark sync --no-enrich
```

`tweetxvault` owns X session authentication. X Bookmark Memory runs `tweetxvault sync bookmarks` before its documented JSON export command and does not copy browser cookies into its database.

To use the official X API instead, set `XBOOKMARK_SOURCE_ADAPTER=official_api`, `XBOOKMARK_X_API_USER_ID`, and `XBOOKMARK_X_API_ACCESS_TOKEN`. The token needs `bookmark.read`, `tweet.read`, and `users.read` scopes.

## Agent request lifecycle

Use one command when a request mentions your bookmarks:

```sh
xbookmark recall 'query terms' --limit 12
```

`recall` performs a foreground sync, searches only after that sync succeeds,
prints JSON results, and exits. Inspect a result with `xbookmark show <tweet-id>`.
No MCP server or background worker is involved.

Recall checks available text and visual indexes and returns each bookmark once; missing or failed processors remain coverage gaps. Media inference is explicit. Use
`--visual` for layout, component, style, design, or inspiration requests, then
inspect the local image identified by `matched_media_id` before relying on it.

## Backfill and verify static images

Run the resumable foreground backfill after installing the search and enrichment extras:

```sh
xbookmark process-images --budget 10
```

The command reports Visual Coverage and exits; rerun it after a failed download
or interrupted batch. Keep the private anchor JSONL and report outside the
repository, then run the read-only acceptance benchmark:

```sh
xbookmark benchmark-visual /private/path/visual-anchors.jsonl --report /private/path/visual-report.json
```

Acceptance requires at least 20 anchors, an 80% coherent-visual-match rate in
the top five, and zero duplicate parent bookmarks.

Do not install cron, launchd, or systemd jobs for this project. The optional
Compose path is also one-shot: `docker compose run --rm sync`.

## Check the archive

```sh
xbookmark doctor
```

Missing LanceDB, FastEmbed, Pillow, Transformers, Torch, Tesseract, or ffmpeg appears as a warning. SQLite integrity or an unwritable data directory appears as an error.

## Back up and restore

Create a disaster-recovery archive:

```sh
xbookmark backup ~/Backups/xbookmark-$(date +%F).tar.gz
```

The backup contains the SQLite database, media, LanceDB index when present, a redacted config copy, version metadata, and SHA-256 hashes. The SQLite/raw archive remains private even with config redaction. `--include-secrets` disables config redaction and should only be used when the backup destination has equivalent protection to the original secrets.

Restore into a dedicated archive directory:

```sh
xbookmark restore ~/Backups/xbookmark-2026-08-24.tar.gz --data-dir ~/restored-xbookmark
```

Restore validates every path, file size, and SHA-256 hash in a temporary directory before it replaces the destination.

## Portable exports

JSONL keeps normalized bookmark data and raw source payloads for migration:

```sh
xbookmark export jsonl bookmarks.jsonl
```

Markdown is convenient for manual browsing and other note systems:

```sh
xbookmark export markdown ./bookmark-notes
```

Use a backup rather than JSONL for disaster recovery because the backup includes media and search state.
