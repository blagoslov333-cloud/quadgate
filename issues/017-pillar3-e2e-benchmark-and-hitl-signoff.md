## Parent PRD

`issues/prd_pillar3_atomic_state_graph.md` (companion spec: `docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`)

## Type

HITL

## PVQ Required

no

## What to build

Build and execute the reproducible Pillar 3 end-to-end benchmark (`benchmarks/pillar3_benchmark.py` + `quadgate bench --suite pillar3`) emitting a signed Markdown/JSON verification report, and complete human-in-the-loop (HITL) review before merging to `main` and starting Pillar 4. Prove on reproducible fixtures (plus a safe read-only/copied snapshot of live host bloat profiles, never corrupting live `~/.quadgate/pass0.db` in unit tests): `>= 85%` / `>600 MB -> < 50 MB` compaction shrinkage, `100%` poisoning rejection & `[UNTRUSTED_DATA_ONLY]` isolation, `>= 90%` token reduction (`<= 32` candidates), `< 3 ms` clean delta checks, `< 5 ms` slice packing, `100%` KV-prefix stability across clean and delta turns, and clean PVQ Triad + full repo test/lint/type checks. See `## Testing Decisions` in `issues/prd_pillar3_atomic_state_graph.md`.

## Acceptance criteria

- [ ] `quadgate bench --suite pillar3 --json` runs deterministically offline and emits a signed report verifying: bloated DB shrinkage (`>= 85%` / `< 50 MB` active target), `100%` injection/poisoning block rate, `>= 90%` token reduction (`<= 32` candidates), `< 3 ms` delta checks, `< 5 ms` slice packing, and `0` KV-prefix invalidations across clean + delta turns.
- [ ] All 3 PVQ Triad specs (`011` compaction/TTL/pin, `012` provenance/quarantine, `015` session KV delta capsules) pass `pvq_check_invariants` + `pvq_solve` with sealed `.formal/invariants.lock` and 3-line `SPEC_AUDIT.md` contract cards.
- [ ] Full `python -m pytest`, `python -m ruff check quadgate tests benchmarks/pillar3_benchmark.py`, and `python -m mypy quadgate` pass `100%` cleanly with zero skipped safety checks.
- [ ] Human operator inspects and signs off on the Pillar 3 benchmark report, `SPEC_AUDIT.md` cards, optional live `~/.quadgate/pass0.db` backup + `quadgate index compact` run, and branch merge before moving to Pillar 4.

## Blocked by

- Blocked by `issues/016-pillar3-cli-daemon-hygiene-and-mcp-tools.md`

## User stories addressed

- User story 22
- User story 23
- User story 24
