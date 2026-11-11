# X Bookmark Memory 0.2.0 repair scope

This source integrates the previously isolated evidence/runtime repair work with
compact bookmark evidence, bounded original-author reply reading, the SOCKS
transport dependency, and the expanded source/visual research skill.

“Fixed” below describes implemented source behavior with regression tests. It
does not claim that the installed runtime, real archive, models, or live source
were upgraded or repaired. The historical repair work was based on
`be9ea91d598c586c5853897f1b2e6a0105cfe4e5`; current integration validation must be
run against the combined source rather than inherited from an older checkpoint.

| Audit ID | Status | Candidate change and regression evidence |
|---|---|---|
| XBM-001 | Fixed | Recall queues changed sources without pretending enrichment ran. Explicit selected `enrich` and public `hydrate-articles` CLI paths support links/media/known threads and supplied X Article bodies. `test_recall_receipt_does_not_claim_remote_or_source_completeness`, selected enrichment and selected article CLI flow. |
| XBM-002 | Fixed | Link extraction classifies bad status, unsupported MIME, empty and challenge responses; only usable partial/extracted bodies become active search evidence. Retryable responses carry Retry-After. Parameterized failed-extraction tests and retry-time fixture. No generic extraction is labeled full-source verified. |
| XBM-003 | Fixed | Per-link parent operation identity plus shared extraction cache attaches the same URL to each parent, including later references. Shared-link and original-fetch-date regressions. |
| XBM-004 | Fixed | Thread keys include ordered current member content, one derived document per parent; known members read under a writer transaction. Append/edit regression and original chronological fixture. Missing remote replies stay unknown. |
| XBM-005 | Fixed | Full note text wins over short text for both adapters; exact imported JSON fields are retained. Long-note/raw fixture and official API mock. |
| XBM-006 | Partially fixed | Bounded CLI capability gate, no first-duplicate stop in requested traversal, page/time limits, transactional receipts, local/remote/index/enrichment separation and repeated-cursor protection. Exact previous remote boundary proof remains unavailable from the supported upstream public CLI; receipt truthfully says unknown. Mocked source receipt/pagination/rate fixtures pass. No live traversal performed. |
| XBM-007 | Fixed | Redacted bounded `show` with document/hash/provenance/read status; structured receipts; rewritten skill requires citations, actual inspection scope and handoff gaps. CLI show/recall and privacy fixtures. Agent compliance in future sessions remains a behavioral acceptance gate, not an automatic claim. |
| XBM-008 | Partially fixed | Additive active/unobserved child and folder state, retained document versions, current-media input validation, stale-index hash filtering, explicit selected link refresh. Removed article/link/folder, changed media and edit-during-download fixtures. Unreported upstream deletion/unbookmarking and same-URL remote changes cannot be inferred from an export; explicit availability remains unknown. Real-data repair is unexecuted. |
| XBM-009 | Fixed | Failed jobs require explicit selected retry, permanent failures stop, transient retries retain attempts/backoff and Retry-After, network failures do not automatically prescribe auth changes. Dependencies process within job/time cap. Queue/worker/rate, selected isolation and sanitized-error regressions. |
| XBM-010 | Fixed | Keyword/dense support merges before text/visual parent ranking; current/kind validation precedes fusion in search and related paths. Existing hybrid/fusion fixtures plus stale-same-parent related regression. |
| XBM-011 | Fixed | Shared exact-or-dot-subdomain hostname predicate for SQL and fused filtering; trailing dots normalize consistently. Lookalike-domain and trailing-dot tests. |
| XBM-012 | Fixed | Explicit bounded full rebuild includes clean source documents, refuses insufficient chunk budget and computes vectors before text table replacement; model mismatch refuses incremental writes. Stale hashes filter before use, including chunk-aware map text. Clean-doc/full-failure and small LanceDB fake-vector tests. No real index rebuild or crash-durability experiment was run. |
| XBM-013 | Fixed | Redacted default evidence, sanitized errors and Markdown/JSONL URLs, no traceback locals, private new archive modes, explicit raw inspection, accurate private-backup warnings and metadata-only status. Synthetic signed URL/cookie/transcript/error tests. Raw archive/backups remain private; unknown secrets in arbitrary prose cannot be universally detected. |
| XBM-014 | Fixed | Removed lossy recursive raw stripping; new imported snapshots preserve exact JSON record fields; malformed rows fail validation. Raw and changed-snapshot tests. Previously discarded source fields cannot be reconstructed retroactively. |
| XBM-015 | Partially fixed | Bounded query-family/alias/source-ranking guidance, text chunks including late sections, capped snippets/post text and document windows, backend degradation reporting, filter-before-fusion and map chunk aggregation. Synthetic query/chunk/filter fixtures pass. Real engineering/design/harness recall quality and private-anchor thresholds remain unmeasured. |
| XBM-016 | Fixed | Candidate-only installer refuses every existing entry point/runtime/skill; inspected tweetxvault version pinned, capability preflight and source/skill/dependency bundle manifest; read-only missing/archive metadata health and Whisper availability. Fake installer/replacement-refusal and CLI status tests. No production install, dynamic agent-routing acceptance or model download performed. |
| XBM-017 | Partially fixed | Job and vector budgets are separate; pending images chosen before slicing and hash/model coverage validated; unknown video duration deferred and ffmpeg audio hard-capped; bounded inspection output. Small-budget resume, oversized text and media input fixtures. Real media throughput, ASR accuracy/duration metadata and the private visual benchmark are not established. |

## Included follow-up corrections

- Validate retained focal identities and relationship ID shapes before importing
  reply/conversation/quote associations. Replayed imports deactivate invalid old
  thread evidence while preserving raw history and unrelated current evidence.
- Generate isolated source launchers before app imports; verify the reviewed
  source runtime, dependency inventory and deployment mapping before invocation.
- Preserve article observation dates on unchanged bodies and distinguish refresh
  attempts from cached imports. Sanitize text before choosing snippet offsets.
- Retain compact `show --evidence`, hostname/resolved-destination matching,
  bounded author self-replies, and the current visual encoder integration.

## Validation and limits

Run `scripts/check.sh` and `scripts/acceptance.sh` on the combined source. The
optional installed-source tests require an explicitly supplied reviewed runtime;
otherwise their skips must be reported. No test-count claim from an earlier
candidate proves this integrated source passed.

Fixture/source tests establish bounded behavior for the inputs they exercise.
They do not establish live freshness, account compatibility, complete source
coverage, private-corpus retrieval quality, OCR/ASR accuracy, or production
migration and rollback. The previous remote collection boundary and unreported
remote deletions remain unknown. Real visual acceptance still needs the private
20-anchor, 80%-top-five benchmark and inspected images.

See the [evidence contract](docs/evidence-contract.md),
[source runtime](docs/source-runtime.md), and
[activation and repair plan](docs/repair-plan.md). Do not install over the active
runtime or migrate/reindex the real archive as a side effect of reviewing this PR.
