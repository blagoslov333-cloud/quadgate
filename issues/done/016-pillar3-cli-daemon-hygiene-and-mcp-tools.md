## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

no

## What to build

Wire Pillar 3 capabilities across every user- and agent-facing entrypoint: add `quadgate index {status, compact, evict, slice, facts}` subcommands in `quadgate/cli.py` (with `--json` support), wire `StateGraphStore`, edge syncing (`_sync_workspace_index`), session delta capsules, and background TTL/incremental-vacuum hygiene into `QuadGateDaemon`, and expose stdio MCP tools (`quadgate_context_slice`, `quadgate_state_facts`, `quadgate_index_maintain`) in `McpBridgeAdapter` (`quadgate/adapters/mcp_bridge.py`) with full daemon/in-memory parity. See `## Implementation Decisions` sections 1, 3, 4, and 5 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [x] `quadgate index status`, `compact`, `evict`, `slice`, and `facts` run cleanly offline from CLI returning deterministic JSON (`--json`) and human-readable storage/slice/fact summaries.
- [x] `QuadGateDaemon` initializes `StateGraphStore` / `HybridContextSlicer` / `DeltaCapsuleAssembler` on unified `pass0.db`, syncs structural/co-change edges alongside `_sync_workspace_index`, persists `miss_event` edges, and schedules non-blocking idle TTL eviction + incremental vacuuming.
- [x] `McpBridgeAdapter` exposes `quadgate_context_slice`, `quadgate_state_facts`, and `quadgate_index_maintain` over JSON-RPC stdio, enforcing Tier-1 air-gap & anti-poisoning rules identically whether connected to a live daemon or falling back in-memory.
- [x] End-to-end CLI, daemon IPC, and MCP bridge integration tests verify clean error handling, air-gap parity, and backward compatibility of existing tools.

## Blocked by

- Blocked by `issues/011-pass0-storage-hygiene-ttl-and-compact.md`
- Blocked by `issues/012-bitemporal-fact-store-provenance-and-anti-poisoning.md`
- Blocked by `issues/013-structural-cochange-and-miss-event-state-edges.md`
- Blocked by `issues/014-hybrid-three-tier-token-budget-context-slicer.md`
- Blocked by `issues/015-mutation-triggered-tail-delta-capsule-and-kv-immutability.md`

## User stories addressed

- User story 5
- User story 20
- User story 21
