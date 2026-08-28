# Multimodal bookmark recall ticket graph

**Spec:** `docs/superpowers/specs/2026-08-27-multimodal-bookmark-recall.md`

Tickets form a dependency graph. A ticket is ready only when every dependency is complete.

## Frontier A

### MMR-1: Normalize static-image text evidence

**Depends on:** none

Preserve source alt text on normalized media, migrate SQLite safely, create indexed alt-text documents with provenance, and keep existing archives compatible.

**Primary files:** `src/xbookmark/models.py`, `src/xbookmark/ingest/tweetxvault.py`, `src/xbookmark/db.py`, focused ingest/database tests.

### MMR-2: Add the disposable visual vector index

**Depends on:** none

Wrap FastEmbed's paired CLIP text/image encoders, store one 512D row per static image in a separate LanceDB table, support content-hash/model idempotency and complete rebuild, and degrade cleanly when optional dependencies or model weights are unavailable.

**Primary files:** `src/xbookmark/index/embeddings.py`, new focused visual-index module, focused unit/integration tests.

## Frontier B

### MMR-3: Add foreground static-image processing

**Depends on:** MMR-1, MMR-2

Add a targeted image-only enqueue/process path that downloads static images, runs OCR, embeds successful images, reports Visual Coverage, resumes safely, and never queues video/GIF transcription or leaves a worker running. Reindex text documents produced by OCR/alt text in the same foreground lifecycle.

**Primary files:** `src/xbookmark/enrich/coordinator.py`, `src/xbookmark/jobs/worker.py` only if required, `src/xbookmark/cli.py`, lifecycle tests.

### MMR-4: Fuse and deduplicate multimodal retrieval

**Depends on:** MMR-1, MMR-2

Query BGE and paired CLIP text/image spaces, perform weighted reciprocal-rank fusion at the parent bookmark, expose matched modality/media evidence, add explicit Visual Recall, and extend related-bookmark discovery without duplicate parents.

**Primary files:** `src/xbookmark/models.py`, `src/xbookmark/index/hybrid.py`, `src/xbookmark/search/filters.py`, `src/xbookmark/search/service.py`, retrieval tests.

### MMR-5: Project the fused multimodal memory map

**Depends on:** MMR-2

Generate one sphere point per bookmark using 40 percent normalized text similarity and 60 percent shared CLIP text-image similarity. Preserve best-image evidence, use normalized centroids for multi-image bookmarks, and retain text fallback when Visual Coverage is incomplete.

**Primary files:** `src/xbookmark/memory_map.py`, existing map integration test.

## Frontier C

### MMR-6: Complete agent, docs, and acceptance contracts

**Depends on:** MMR-3, MMR-4, MMR-5

Update the installed skill and user documentation, add the real-anchor visual benchmark/report, install the runtime, run the initial foreground backfill, verify text regression and clean shutdown, and record acceptance evidence.

**Primary files:** `skills/x-bookmarks/SKILL.md`, `README.md`, `docs/architecture.md`, `docs/operations.md`, acceptance tooling and evidence.

### MMR-7: Promote visual encoder to SigLIP2 after benchmark gate failure

**Depends on:** MMR-6

Replace the failed-gate paired CLIP provider with one local `google/siglip2-base-patch16-224` text/image model. Preserve separate visual storage and fail-open foreground behavior, batch image inference, prefer MPS with CPU fallback, and rebuild the disposable visual index before rerunning the unchanged private anchors.

## Completion

All tickets complete only when full repository checks and live acceptance pass, code review findings are fixed, the draft PR is ready for review, and implementer worktrees are removed.
