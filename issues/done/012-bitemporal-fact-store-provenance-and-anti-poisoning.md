## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

AFK

## PVQ Required

yes

## What to build

Build the deep module `StateGraphStore` (`quadgate/index/state_graph.py`) backed by the `bi_temporal_facts` table in unified `pass0.db`, delivering non-destructive bi-temporal versioning (`valid_from_ns`, `valid_to_ns`, `ingested_at_ns`, `expires_at_ns`), point-in-time `as_of` queries, mandatory provenance metadata (`source_type`, `writer_id`, `trust_tier`, `reviewed`), deterministic write-time anti-poisoning rejection, normalized token-Jaccard (`>= 0.85`) near-duplicate suppression, escaped `[UNTRUSTED_DATA_ONLY]` quarantine formatting for `tier3_untrusted_data`, and uniform Tier-1 privacy air-gap checks. Protect the provenance and untrusted-data quarantine state machine with a PVQ Triad specification. See `## Implementation Decisions` section 2 in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [x] Superseding or retracting `(workspace_hash, subject_key, predicate)` atomically closes `valid_to_ns` on prior active facts without overwriting history, supporting both active-only and `as_of_ns` point-in-time queries plus automatic `expires_at_ns` TTL filtering.
- [x] Every write validates a strict `BiTemporalFact` provenance contract (`extra="forbid"`), rejects unverified prompt-injection/role-override/delimiter-breakout/encoded-exfil/lock-tamper payloads `100%` deterministically, and suppresses near-duplicate active facts with token Jaccard similarity `>= 0.85`.
- [x] Facts flagged unreviewed external or `tier3_untrusted_data` are forcibly downgraded/quarantined and formatted exclusively inside escaped, non-executable `[UNTRUSTED_DATA_ONLY]` data delimiters—never into instruction slots.
- [x] `check_text_air_gap` and `is_sensitive_content` flag private keys, PII/PHI, or `.env`/vault references identically across fact storage and emission (`cloud_egress_allowed = False`).
- [x] Triad spec + red-first mutation proof + `.formal/invariants.lock` + 3-line `SPEC_AUDIT.md` cover provenance enforcement and untrusted-data quarantine invariants.

## Blocked by

- Blocked by `issues/011-pass0-storage-hygiene-ttl-and-compact.md`

## User stories addressed

- User story 6
- User story 7
- User story 8
- User story 9
- User story 10
- User story 11
- User story 16
- User story 22
