# Evidence contract 0.2.0

This contract is additive to the product specification and takes precedence over
older lifecycle wording for this review candidate. It does not authorize rollout.

A sync receipt records run ID, start/finish time, adapter mode, bounded source
page count/stop reason when exposed, local export row/digest and imported counts.
`remote_coverage` and `previous_boundary_reached` remain `unknown`: the supported
upstream CLI does not expose a verifiable witness of every encountered bookmark.
The wrapper requests bounded backfill mode to avoid first-duplicate early stopping,
without `--full` or `--head-only` resetting upstream state. Missing capability flags
fail before sync. Five pages and 60 seconds per subprocess are defaults. Official
API requests have a five-page cap, three attempts per page, bounded retry waits,
a foreground deadline checked before requests, and repeated-cursor rejection.
The API request timeout can extend elapsed time past the deadline by one request.

Local export import is separate from remote source traversal. Export-file mode
never proves remote freshness. Exact JSON record fields are preserved for newly
imported snapshots; serialized whitespace is not a promise of original HTTP bytes.
Raw fields lost by older versions cannot be recreated without a source reread.

Evidence states are `not_attempted`, queued/running job states, `retryable`,
`blocked`, `unsupported`, `empty`, `preview`, `partial` or `extracted`. Current HTML extraction
conservatively yields `partial`, not full source verification. Job completion only
means that operation returned: a blocked page can be a completed classification
job and still contain no usable source evidence. Failed/empty bodies never replace
accepted bodies as searchable current documents. Previous text is retained locally
and inactive after a failed refresh. Cache attachments retain their original fetch
date. `--refresh-links` is an explicit selected-source refresh, not a TTL promise.
No JS/PDF extractor or external video transcription capability is invented.
`hydrate-articles` uses the public selected upstream refresh command with at most
10 numeric post IDs, a capability check and an explicit limit. It does not sync the
collection or change its checkpoint. Returned article bodies remain partial evidence;
previews are labeled preview and missing bodies remain an explicit gap.

A source document has a canonical parent ID, stable document ID/hash, provenance
and observation timestamp. Source creation/save/observation/fetch dates differ.
Derived thread evidence covers only known archived members. Images require current
canonical ownership/hash and the current encoder configuration before reuse.
OCR, ASR and generated descriptions are attributed separately. Video frames and
external article imagery are outside static-image coverage. OCR/ASR may be empty;
availability is not equivalent to accurate or complete interpretation.

An edit marks missing child associations unobserved while preserving them and
prior document versions. Absence in a partial export never proves deletion or
unbookmarking. Availability remains unknown unless a source explicitly reports it.
Downloaded media uses expected URL/local-path identity and compare-and-store;
text derivations validate input file hash before becoming searchable. Threads
build under a writer transaction. Stale index hashes are filtered before fusion
for search, related results and map inputs. Missing same-URL remote changes cannot
be detected without a selected refresh; no perpetual freshness is promised.

Budgets are independent: jobs (and their dependencies), vector chunks/documents,
media bytes/time, and inspection text windows. Text chunks are at most 1,800
characters with 200-character overlap; a full document remains dirty unless all
its chunks fit and are acknowledged. Full text rebuild refuses an insufficient
explicit vector/document budget before replacement. A failed embedding step leaves
the previous table intact. Incremental writes refuse a model mismatch. Visual
model mismatch similarly requires explicit full rebuild, rather than erasing
unprocessed image vectors during a small incremental run.

`show` defaults to redacted evidence, at most 100 document metadata records, 20
historical-version metadata records and an 8,000-character shared document-text
window. Transcript segment bodies are omitted from provenance; their count is
returned. Use document ID plus offset to inspect a specific source in pieces.
This is a text budget, not an exact serialized JSON byte limit. Search result text
is capped at 2,000 characters with `text_has_more`; snippets at 1,000. Raw inspection
is explicit private-local work, never the default handoff format.

Agent read status starts `not_opened`. The agent must record its actual inspected
scope and citations; successful extraction, search, a returned window or a
completed command never changes agent inspection status automatically. Answers
must distinguish source claims, directly inspected facts and inference. Handoffs
carry receipts, selected IDs/citations, hashes, query families, gaps and deferred
actions; they exclude raw exports, signed URLs, config, auth and logs.

The installer stages a candidate runtime and skill without replacing any existing
runtime or any of the three CLI links. It pins the inspected tweetxvault release,
checks bounded-sync capabilities at runtime, and records source/skill hashes and
dependency versions. Package presence and a directory are not model/index/auth
acceptance. `status`/`doctor` do not authenticate or initialize a missing archive.

## Independent review lifecycle clarifications

Redacted output sanitizes credential fields and every embedded HTTP URL, including
recognized query and fragment tokens, API keys and Google signing fields. Raw
source storage remains private and lossless. A failed transport refresh records
`retryable` (or `failed` for a nontransport rejection), clears its current HTTP
status and deactivates prior article search evidence without erasing retained text.
Empty OCR/transcription is an observed `empty` attempt; absence is `not_attempted`,
and current-input queued/failed work is reported separately.

Thread invalidation covers old and new conversation parents. An inactive derived
document can rebuild even if its content-addressed job completed in an earlier
cycle. Source import compares normalized text/conversation as well as raw identity.
Visual rows must pass current ownership/hash checks before parent deduplication.
A linked-document match exposes its evidence URL separately from the canonical
post URL. Date filters use exclusive UTC calendar dates in all backends.

Recall uses either a verified isolated base-only runtime or a supported public
no-embedding flag. Inspected upstream 0.2.5 lacks the flag. The managed runtime
checks its lock/package/source hashes, prohibits startup hooks/model dependencies,
and dispatches bounded public CLI operations under -I -S -B. Complete installed
CLI acceptance used fake HTTP/auth/storage, not real X/model evidence. Source
errors retain safe controlled classifications, never arbitrary diagnostics.

Public text is redacted as complete semantic input before pagination or excerpts.
Offsets and next_offset address sanitized text, while content hashes still identify
private original source. Recognized credential aliases and bounded nested URL
encoding are sanitized; excessive encoded nesting is withheld conservatively.
Per-target article refresh attempts are durable receipts separate from local cache
imports. Failed/unknown refresh retains previous text/history and observation date;
its last_refresh_attempt is exposed without falsely labeling that body fresh.

Generated public source launchers enter the concrete checked interpreter before
app imports. The staged path mapping is shared by Settings and bundle provenance;
custom deployment layouts do not depend on a sibling-directory name. Session
adapter overrides remain explicit and do not redefine staged bundle identity.
Fusion locates sanitized excerpts within sanitized full text, retaining match
context without returning raw boundary fragments. An unchanged supplied/cached
X Article body keeps its prior body observation date even when unrelated raw
metadata changes; last_refresh_attempt carries the separate attempt time/state.

## Retained focal relationships

For the pinned public export shape, normalized conversation/reply/quote IDs can
fall back to the focal raw_json.legacy object. Explicit normalized fields win;
conflicting focal identity, quoted child objects and malformed raw data never
supply focal relationships. Exact raw record fields remain unchanged. Bounded
evidence exposes the known IDs without implying related content was read.
Normalization checkpoint version 7 replays an unchanged export previously seen
under versions 5 or 6 so newly recognized relationships can be reconciled locally.
That import version is not a remote traversal or freshness witness. Same-raw
upsert compares reply/quote fields too. No production data repair is implied.

Retained fallback relationship IDs accept trimmed nonblank strings or positive
integers; booleans, floats, collections, null and blank values are rejected.
Every supplied focal root rest_id/id_str and legacy.id_str must agree with the
normalized post ID. An invalid or conflicting supplied focal identity rejects all
fallback relationships. Quoted-child identity fields do not participate. Explicit
normalized-field behavior is preserved.
