# X Bookmark Memory Specs

This file is the entry point for the product and implementation specifications for X Bookmark Memory.

## Product and architecture spec

- [Full design specification](docs/superpowers/specs/2026-08-24-x-bookmark-memory-design.md)
- [Architecture overview](docs/architecture.md)

The design specification defines the goals, data model, ingestion boundaries, enrichment model, retrieval behavior, MCP surface, scheduling, privacy constraints, backup strategy, and acceptance criteria.

## Implementation plan

- [Full implementation plan](docs/superpowers/plans/2026-08-24-x-bookmark-memory-implementation.md)
- [Operations guide](docs/operations.md)

The implementation plan breaks the system into verifiable slices covering archive storage, import adapters, hybrid retrieval, MCP, enrichment, continuous sync, backup/restore, packaging, and end-to-end verification.

## Source of truth

The files linked above are the canonical specs. This index intentionally links to them instead of copying their contents so the repository has one source of truth for each document.
