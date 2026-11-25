## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

yes

## What to build

Build the deep module `DeltaCapsuleAssembler` (`quadgate/index/delta_capsule.py`) and wire mutation-triggered tail delta capsules into Turns `2..N` of `GateEngine.evaluate_gate1_intake`. Track per-session workspace/fact snapshots (`< 3 ms` change check): emit `VerdictAction.ALLOW` (`0` bytes) whenever indexed files (`mtime_ns`, `content_hash`, AST `function_hashes`) and active verified facts are unchanged; on genuine mid-session mutations, emit **one** canonically sorted, token-capped `[STATE_DELTA_CAPSULE]` strictly appended at the prompt tail so system prompts and earlier turns remain 100% byte-identical (`0` KV-cache invalidations); reset snapshots cleanly on `compact_reset`. Protect session snapshot & KV-prefix immutability with a PVQ Triad specification. See `## Implementation Decisions` section 5 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [x] Clean Turns `2..N` with unchanged files and active facts complete delta detection in `< 3 ms` and return `VerdictAction.ALLOW` with `tail_hints = []` and `0` bytes appended.
- [x] Simulated mid-session file edits (mtime/hash or AST function hash drift) or newly committed active `bi_temporal_facts` emit one canonically sorted, budget-capped `[STATE_DELTA_CAPSULE]` strictly at the tail of Turn `> 1`, while keeping system prompt and Turns `1..t-1` byte-for-byte identical.
- [x] Any `tier3_untrusted_data` deltas are escaped inside `[UNTRUSTED_DATA_ONLY]` blocks and any Tier-1 sensitive changes set `cloud_egress_allowed = False`; `compact_reset=True` clears prior snapshot state and emits a fresh Turn-1 anchor slice.
- [x] Triad spec + red-first mutation proof + `.formal/invariants.lock` + 3-line `SPEC_AUDIT.md` cover session snapshot transitions, silent clean turns, and upstream prefix immutability invariants.

## Blocked by

- Blocked by `issues/012-bitemporal-fact-store-provenance-and-anti-poisoning.md`
- Blocked by `issues/014-hybrid-three-tier-token-budget-context-slicer.md`

## User stories addressed

- User story 16
- User story 17
- User story 18
- User story 19
- User story 22
- User story 23
