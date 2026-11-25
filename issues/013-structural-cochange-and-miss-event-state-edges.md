## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

no

## What to build

Extend unified `pass0.db` and `StateGraphStore` with the persistent typed directed graph table `state_edges` (`imports`, `cochange`, `miss_event`, `fact_ref`, `calls_hint`), wiring extraction bridges from `AstGistIndexer` (resolved imports and fan-in neighbors), `CoChangeGraph` (`w > 0.40`), and `SelfHealingEngine` (`miss_event` links). Ensure structural and associative neighborhoods survive daemon restarts and compound organically while leaving raw `read_file` and `grep_search` tools enabled to feed miss reinforcement. See `## Implementation Decisions` section 3 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [ ] `state_edges` schema (`workspace_hash`, `src_node`, `dst_node`, `edge_type`, `weight`, `evidence_count`, `updated_at_ns`, `expires_at_ns`) and `StateEdge` contract (`extra="forbid"`) support idempotent upserts, TTL expiration cleanup, and directional neighbor queries.
- [ ] Syncing workspace AST gists and Git history populates `imports` edges and `cochange` edges (`w > 0.40`) into `state_edges`, queryable across restarts without re-parsing unchanged repositories.
- [ ] Un-hinted file opens followed by mutations recorded through `SelfHealingEngine` persist/reinforce `miss_event` edges (`evidence_count` incremented) inside unified `pass0.db` while leaving raw read/grep paths unblocked.
- [ ] TTL/workspace eviction in `SqliteFtsStore` cleanly removes orphaned `state_edges` alongside `bi_temporal_facts`.

## Blocked by

- Blocked by `issues/011-pass0-storage-hygiene-ttl-and-compact.md`
- Blocked by `issues/012-bitemporal-fact-store-provenance-and-anti-poisoning.md`

## User stories addressed

- User story 12
- User story 13
