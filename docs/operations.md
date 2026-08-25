# Operations

## Run a sync

Use the default `tweetxvault` adapter:

```sh
xbookmark sync --enrich-budget 100
```

`tweetxvault` owns X session authentication. X Bookmark Memory runs `tweetxvault sync bookmarks` before its documented JSON export command and does not copy browser cookies into its database.

To use the official X API instead, set `XBOOKMARK_SOURCE_ADAPTER=official_api`, `XBOOKMARK_X_API_USER_ID`, and `XBOOKMARK_X_API_ACCESS_TOKEN`. The token needs `bookmark.read`, `tweet.read`, and `users.read` scopes.

## Run every three hours

For cron:

```cron
0 */3 * * * /absolute/path/to/xbookmark sync --enrich-budget 100
```

On Linux or macOS, `scripts/install-service.sh` installs the user-level systemd timer or LaunchAgent. It does not require root access.

Docker Compose runs the same command every 10,800 seconds. Put the required authentication values in the Compose environment and mount the archive at `/data`.

## Check the archive

```sh
xbookmark doctor
```

Missing LanceDB, FastEmbed, MCP, Tesseract, or ffmpeg appears as a warning. SQLite integrity or an unwritable data directory appears as an error.

## Back up and restore

Create a disaster-recovery archive:

```sh
xbookmark backup ~/Backups/xbookmark-$(date +%F).tar.gz
```

The backup contains the SQLite database, media, LanceDB index when present, a redacted config copy, version metadata, and SHA-256 hashes. `--include-secrets` disables config redaction and should only be used when the backup destination has equivalent protection to the original secrets.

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
