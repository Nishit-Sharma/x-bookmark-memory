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

   For layout, components, style, design, or visual-inspiration requests, select
   Visual Recall so visual rank has twice the influence:

   ```sh
   xbookmark recall '<query>' --visual --limit 12
   ```

2. Inspect promising results before relying on them:

   ```sh
   xbookmark show <tweet-id>
   ```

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
