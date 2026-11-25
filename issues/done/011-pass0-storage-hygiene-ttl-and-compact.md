## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

yes

## What to build

Implement Pass-0 storage hygiene, incremental auto-vacuuming, idle-workspace TTL eviction, configurable trigram indexing (`bounded`, `off`, `full`), consistent `2,000`-file workspace indexing bounds, and explicit `quadgate index compact` / `status` / `evict` storage health foundations inside the unified `pass0.db` SQLite store (`SqliteFtsStore` + `AstGistIndexer` + Pydantic `IndexCompactionReport` / `TrigramMode` contracts with `extra="forbid"`). Add `workspace_meta` tracking (`last_accessed_ns`, `last_indexed_ns`, `file_count`, `fact_count`, `edge_count`, `trigram_mode`, `pinned`, `ttl_days=30`), safely migrate legacy `auto_vacuum=NONE` databases via one-time `VACUUM`, purge expired unpinned workspaces across all tables, and protect active/pinned storage state with a PVQ Triad specification. See `## Implementation Decisions` section 1 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [x] Unified `pass0.db` initializes with `PRAGMA auto_vacuum = INCREMENTAL` and safely migrates legacy `auto_vacuum = 0` databases during `compact()` / hygiene upgrade so freed pages shrink file size on disk.
- [x] `workspace_meta` tracks workspace access timestamps, entity counts, `pinned` flag, `ttl_days` (default `30`), and `trigram_mode` (`bounded`, `off`, `full`), with `bounded` curbing 30×+ substring index bloat and `off` omitting `gists_trigram` inserts while keeping `gists_fts` search accurate.
- [x] `QUADGATE_MAX_INDEX_FILES` (`2,000` default) and idle unpinned TTL eviction purge stale workspace rows from `gists`, `gists_fts`, `gists_trigram`, and `workspace_meta` without ever deleting `pinned = 1` or unexpired workspaces.
- [x] `IndexCompactionReport` and storage stats expose pre/post bytes, reclaimed bytes, purged workspaces/rows, and workspace breakdowns cleanly with `extra="forbid"`.
- [x] Triad spec + red-first mutation proof + `.formal/invariants.lock` + 3-line `SPEC_AUDIT.md` cover the storage compaction, TTL eviction, and pinned-workspace preservation state machine.

## Blocked by

None - can start immediately

## User stories addressed

- User story 1
- User story 2
- User story 3
- User story 4
- User story 5
- User story 22
