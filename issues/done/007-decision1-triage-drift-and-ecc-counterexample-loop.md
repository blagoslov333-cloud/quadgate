## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Wire Decision 1 (`noul`, `choice`, `score`) directly into QuadGate's Pass-0 risk triage, continuous commit drift maintenance, cheap-first parallel spec authoring (`K=3` Floor/Mid candidates filtered by syntax + canary + Decision 1 fidelity), and counterexample root-cause healing loop across the 4 calibrated FV dimensions (`risk_tier`, `anti_gaming_veto`, `drift_class`, `clause_coverage`). Unchanged function AST hashes skip triage and solvers in `< 3 ms` at `$0.00`; changed ASTs route through Decision 1 to pick the solver lane and classify counterexamples (`SYNTAX_OR_TYPE_ERR`, `MODEL_FIDELITY_BUG`, `REAL_CODE_BUG`, `VACUOUS_DEADLOCK`, `STATE_EXPLOSION`) for 1-strike ECC healing without ever allowing Decision 1 to skip changed logic or weaken locked invariants. See `## Implementation Decisions` sections 4 and 5 in the parent PRD.

## Acceptance criteria

- [ ] Unchanged normalized function AST hashes (`S8`) short-circuit maintenance checks in `< 3 ms` at `$0.00` even when sibling helpers or file SHAs change.
- [ ] Changed ASTs run compressed Pass-0 risk triage + solver routing (`choice`: `fizzbee`, `z3`, `fast_check`, `hypothesis`, `tlc`, `quint`, `kani`, `lean4`), never dropping verification when AST hashes differ (`S2`/`S9` safety proof).
- [ ] Cheap-first `K=3` spec synthesis filters drafts via deterministic syntax + canary + Decision 1 fidelity scoring and integrates with Gate 3 ECC promotion.
- [ ] Counterexample root-cause classification triggers at most 1 Floor repair on `SYNTAX_OR_TYPE_ERR`/`VACUOUS_DEADLOCK`, halts immediately on `REAL_CODE_BUG`, and promotes on `STATE_EXPLOSION` under the 1-strike circuit breaker.
- [ ] Grey-zone outcomes log cleanly to `.quadgate/logs/grey_zone.jsonl` for incremental `ECE <= 0.04` calibration.

## Blocked by

- Blocked by `issues/001-decision1-multitype-criteria-driver.md`
- Blocked by `issues/002-function-ast-hash-and-yield-boundary-indexer.md`
- Blocked by `issues/004-triad-spec-validator-and-sync-z3-fizzbee-runner.md`

## User stories addressed

- User story 12
- User story 13
- User story 14
- User story 20
