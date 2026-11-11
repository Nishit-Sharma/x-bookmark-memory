# Bounded activation and archive repair plan — not executed

The source candidate can be reviewed and built now. Installation over production,
real archive migration, reindexing and live source refresh require a separate
review/approval. The current production entry points, installed skill and real
archive have not been changed. No private archive was copied into this workspace.

## Gate 1: review the candidate

Review `FIXES.md`, this contract, `skills/x-bookmarks/SKILL.md`, the full Git patch,
regressions and the wheel/source archive. Compare staged source hashes with the
manifest. The installer defaults to `<checkout>/.candidate-install`, persists its exact source
path in the staged app runtime, generates shell launchers before app import, and refuses any
existing runtime/skill/CLI target and performs no production activation. Its
full main-runtime dependency installation was not run. A separate locked base-only
source runtime was installed into this task workspace from official PyPI wheels;
its complete public CLI passed fake-provider checks, not live/auth acceptance. Use only the guarded candidate installer; the older `install-local.sh` route is not
covered by its replacement protections and is not a rollout route. Optional full dependency
installation, model cache/downloads and user browser/auth compatibility remain
separate acceptance checks.

## Gate 2: obtain a protected, quiescent snapshot

Verify read access without changing accounts/auth or opening the live archive for
writes. Agree on a protected snapshot location and retention duration first. Do
not put a real archive snapshot in shared file storage or a public Git repository.

When access is approved and no sync/enrichment writer is active, make a SQLite
online backup to the review location, copy only required media/index files, and
record source file sizes/hashes and SQLite `PRAGMA integrity_check` on the copy.
Do not use an inconsistent bare copy of a WAL database. Record rollback ownership
and keep the production runtime, skill and data together as the prior version.
No command at this gate was executed against production.

## Gate 3: schema migration on the copy only

Run the candidate against the explicit snapshot directory. Normal CLI opens refuse
legacy schema. After verifying its backup, `migrate --data-dir <snapshot> --confirm`
adds schema 2 to that copy: active/unobserved child state, source status, document
versions and sync receipts. Existing non-post evidence is conservatively inactive
until revalidated. Source/raw/history is retained, not purged. Migration does not
reindex, sync, authenticate or validate old extractions. Compare row counts and
hashes of retained source records before/after; check integrity again.

If the migration or inspection fails, stop. Preserve the failed copy as evidence
and use the verified prior snapshot; do not replace or delete the live archive.

## Gate 4: a user-selected small research sample

Choose at most **10 bookmark IDs** spanning long text, shared article links,
known thread updates, images and a video. Record exact IDs privately at review,
not from guessed examples. Inspect metadata first. No whole-archive enrichment.

For those IDs only, queue selected link/media/thread work with a cumulative
**20-job** cap. `--refresh-links` is opt-in for current article rereads;
`--retry-failed` is opt-in after reviewing classified failures. Start with external
vision disabled. Media max bytes and declared duration limits remain in force;
unknown video duration defers transcription. A selected video needs an agreed
CPU/time/storage budget before any real ASR acceptance. Stop on unexpected auth,
paid service, unsupported MIME or unplanned model download.

Inspect post/article/image/transcript evidence individually. Blocked, partial,
empty or unsupported sources stay explicit gaps. Confirm shared links attach to
each selected parent and removed children remain historical. Verify source dates
and input hashes; never label fixture results as real archive validation.

## Gate 5: bounded index and source acceptance

On the copy, start with at most **50 documents and 50 text vectors/chunks**.
Long documents that cannot fit stay dirty; increasing the budget needs another
explicit step. `reindex --full --budget N` replaces only the text table after all
requested embeddings are produced; choose N only after counting required chunks.
Do not run full rebuild over the live archive as a side effect of a CLI upgrade.
For images, use at most **10 jobs and 10 pending vectors** per invocation; verify
current source hashes/encoders as well as counts. These are separate work limits.

For a visual encoder change, there is no public full-visual-rebuild CLI route.
Stop ordinary image indexing on a model mismatch. On the approved snapshot only,
prepare a dedicated small candidate index directory, explicitly inventory the
selected current `VisualImageRecord` inputs and total count against the agreed
vector cap, then call the existing `LanceVisualIndex.rebuild(selected_records)`
with the reviewed encoder. This replaces the destination visual table, so never
point it at production or present a selected subset as complete coverage. Keep
the prior index, compare media IDs/hashes/encoder dimensions, inspect the selected
images and validate search/related before considering activation. No visual
rebuild or rollback rehearsal was executed here; a public CLI route can be reviewed
as a later usability change without bypassing these gates.

Use a small private anchor set to compare engineering/design/harness relevance,
aliases, strict filters and late article text. Record misses and backend degradation.
Real visual acceptance still requires inspected images and the existing 20-anchor
80% top-five gate; it was not established by this code task.

Before any live refresh, review the managed model-free source-runtime manifest,
its exact wheel-hash lock and checked bootstrap. The new candidate isolated route
passed complete public CLI and managed recall tests with fake HTTP/auth/storage.
It checks source/package hashes, refuses model dependencies or startup hooks and
limits public operations. No optional model package or upstream embedding patch
is used in that source runtime. Runtime mutation requires re-staging and review;
do not refresh dependencies in place. The base lock is currently CPython 3.12 /
macOS arm64; other platforms fail closed pending a reviewed lock.

External executables without the verified managed runtime still need a public
no-embedding flag. Inspected tweetxvault 0.2.5 lacks it and remains refused on that
route. Do not bypass guards, patch installed upstream code, change accounts/auth,
or treat an explicit old export as a fresh remote read.

Only after runtime review and separate live authorization, perform
**one** live refresh capped at five pages and the source time budget. Record its receipt. The current upstream CLI
cannot prove the exact prior boundary, so that field must remain unknown even
when the command succeeds. Do not escalate into thousands of posts to force a
complete label. A timeout can leave upstream pages committed; inspect state
before retrying and do not alter auth in response to a non-auth error.

## Gate 6: production activation decision

Present measured sample outcomes, remaining failures, source/runtime/skill hashes,
schema/index versions, migration duration/storage and rollback instructions.
The user chooses archive/current defaults, retention/encryption, refresh policy,
external processing, optional model downloads and any larger historical repair.
Choose final app/source runtime paths before staging. Do not assume virtualenvs
or generated launchers can be relocated afterward; regenerate and verify the
mapping, manifest and launchers at any approved new location.
Activate matching runtime and skill together only after approval. Preserve the
previous runtime/skill/data snapshot; rollback must restore all three consistently.
Reverting only the executable after a schema/index change is not a proven rollback.

No permanent deletion or purge is part of this plan. Raw content lost in older
versions is irrecoverable without a new source read. Upstream deletion, same-URL
remote changes and unavailable article/transcript bodies remain unknown until
actually observed. Code fixes and unexecuted real-data repairs must stay separate
in every morning summary.

Relative installation overrides are made absolute against the installer's calling
physical working directory before any side effects. App/source/bin/skill paths
then use those same absolute values throughout staging and linking. Review the
resulting mapping and all three public link targets before activation; the
installer/link regression uses fake provisioning and does not replace production.
