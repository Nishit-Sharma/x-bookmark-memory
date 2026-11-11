---
name: x-bookmarks
description: Syncs and searches the user's private local X/Twitter bookmark archive. Use whenever the user mentions their bookmarks, saved X posts, bookmarked links, design inspiration, saved components, or asks to reuse something they saved on X.
---

# X bookmarks

Use the local `xbookmark` CLI. Do not use the paid X API or X MCP.

## Per-request workflow

1. Run one foreground sync and search. Recall checks both Text Evidence and
   Visual Evidence, fuses their ranks, and returns each parent bookmark once:

   ```sh
   xbookmark recall '<query>' --limit 12
   ```

   `recall` syncs from tweetxvault, searches the local archive, then exits. Do not
   continue with stale results if sync fails.

   After that successful refresh, use `xbookmark search '<query>' --limit 12`
   for additional queries against the same local snapshot.

   For layout, components, style, design, or visual-inspiration requests, select
   Visual Recall so visual rank has twice the influence:

   ```sh
   xbookmark recall '<query>' --visual --limit 12
   ```

2. Inspect promising results before relying on them:

   ```sh
   xbookmark show <tweet-id> --evidence
   ```

   The compact JSON includes exact archived links, media storage/error metadata
   and indexed-document provenance. Use plain `show` when full source bodies or
   the raw export are needed. Stored paths/status do not prove media was viewed.

   For a result whose `matched_modalities` includes `visual`, find its
   `matched_media_id` in the shown bookmark's `media` list and inspect that
   image's `local_source_path`, or its `local_relative_path` under the archive
   data directory, with the available image-viewing tool. Do not rely on a visual
   match that you could not inspect.

3. Use the bookmark's post text, author, links, media metadata, and child content
   as private research context. Open live links only when the task benefits from
   current verification. Say when a recommendation came from the bookmark archive.

4. Stop when the foreground commands return. They do not leave a server running.

## Query syntax

Combine ordinary terms with `from:`, `domain:`, `folder:`, `has:media`,
`has:link`, `kind:`, `after:YYYY-MM-DD`, and `before:YYYY-MM-DD`.

Use an empty query to list the newest bookmarks:

```sh
xbookmark recall '' --limit 20
```

Empty queries use source collection order where available; text queries rank
relevance. Archive first-seen times may substitute for missing bookmark times.
`source_revision` is an ordering value, not a timestamp.

## Interactive memory map

To explore every indexed bookmark as a private 3D semantic sphere, run:

```sh
xbookmark map
```

It performs one foreground sync, writes and opens a local HTML map, then exits.
Use `--no-open` to only regenerate the file. It does not start a web server or
leave a process running.

## Failures

- If `xbookmark` is missing, ask the user to rerun `scripts/install-agent.sh`
  from the x-bookmark-memory repository.
- If tweetxvault authentication fails, run `tweetxvault auth check` once. When
  it reports missing cookies, ask the user to sign into `x.com` in a supported
  local browser, then retry with that browser (for example,
  `tweetxvault auth check --browser chrome`). Never request cookies, tokens, or
  passwords.
- For Helium on macOS, use the configured `tweetxvault-helium` executable with
  browser `helium` and its `Default` profile. The profile path is not a secret;
  cookie values are and must never be printed.
- Do not start Docker Compose services, cron, launchd, or systemd. Do not create
  background jobs.

### Read the original author's follow-up replies

`show` now includes an `author_thread` section by default. It uses the configured tweetxvault account to inspect the selected post and a bounded set of visible follow-up pages, then caches the result privately for 24 hours. Reading `--evidence` and then plain `show` reuses that cache. Root-only bookmark sync remains unchanged; it does not crawl every saved conversation.

```sh
xbookmark show <tweet-id>
xbookmark show <tweet-id> --refresh-thread
xbookmark show <tweet-id> --offline
xbookmark show <tweet-id> --no-thread
```

Before concluding that a hook post lacks its promised skill, prompt, repo, or instructions, read the full `author_thread.posts` text and exact links. Replies are selected by stable author ID and an unbroken parent-to-child self-reply path, not display name. Follow-up pages and terminal author replies are inspected within a total budget of six requests and sixty selected posts. Each post retains its ID, URL, parent ID, quote ID, source hash, and links. Quoted posts, unrelated same-author posts, and other people's reply branches are not treated as the author's continuation. This deliberately does not collect author responses through other users.

Check `status`, `stop_reason`, `cache`, `fetched_at`, `pages_fetched`, and `coverage_note`. Parent-before-child order preserves thread structure; siblings use status-ID order. `observed` means visible pages were exhausted within this reader's scope, never that all replies exist or were seen. X can hide, rank out, delete, or withhold replies. Unsupported continuation cursors, request/post limits, missing focal posts, missing identity, and access failures remain explicit. `previously_observed_posts` and a `stale` cache are historical evidence, not current verification. Use `--refresh-thread` only when a newer read matters.

The selected replies are a searchable `author_thread` document attached to the original bookmark, not additional bookmark records. They can help later search after inspection; a root-only corpus search still cannot find every never-opened thread. `--offline` never requests live thread data, and `--no-thread` preserves root-only output. A failure still returns the root and explicit unavailable or stale thread status. Do not silently call this full-thread coverage. If `missing_socksio` is reported, the configured proxy requires that optional dependency; preserve network settings and ask before installing it. Never print authentication data.
