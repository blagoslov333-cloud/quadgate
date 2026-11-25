## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

no

## What to build

Build the deep module `HybridContextSlicer` (`quadgate/index/slicer.py`) and wire progressive 3-tier (`Full`, `Compact`, `Skeleton`) token-budget slicing into Turn-1 `GateEngine.evaluate_gate1_intake`. Rank candidates by fusing FTS5 BM25 relevance, AST fan-in/import proximity, co-change weights (`w > 0.40`), `miss_event` links, and active bi-temporal facts, packing results strictly within caller token budgets in `< 5 ms`, capping structured candidate output at `<= 32` items for Pillar 4 local cross-encoder readiness, and enforcing Tier-1 air-gap plus `[UNTRUSTED_DATA_ONLY]` escaping across every packed item. See `## Implementation Decisions` section 4 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [ ] `HybridContextSlicer.slice()` returns a strict `ContextSliceBundle` (`extra="forbid"`) respecting total token budget, assigning `Full` (gist, AST hashes/yields, active facts, bounded snippet), `Compact` (symbols, gist, edge reason), and `Skeleton` (path + top symbols) tiers cleanly.
- [ ] Structured slice candidates are hard-capped at `<= 32` entries ordered deterministically by fused relevance score so downstream local CPU cross-encoders stay within budget.
- [ ] Any Tier-1 private file/secret/PII in candidates or linked facts flips `cloud_egress_allowed = False` and redacts sensitive snippets from cloud-bound slices; `tier3_untrusted_data` facts render strictly inside `[UNTRUSTED_DATA_ONLY]` delimiters.
- [ ] Turn-1 `GateEngine.evaluate_gate1_intake` uses hybrid graph + slice ranking when `StateGraphStore` / `HybridContextSlicer` is attached while preserving existing non-graph caller behavior and `< 5 ms` slice packing latency on standard workspaces.

## Blocked by

- Blocked by `issues/012-bitemporal-fact-store-provenance-and-anti-poisoning.md`
- Blocked by `issues/013-structural-cochange-and-miss-event-state-edges.md`

## User stories addressed

- User story 14
- User story 15
- User story 16
- User story 23
