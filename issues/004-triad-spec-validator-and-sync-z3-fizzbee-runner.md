## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Build the end-to-end Triad formal verification runner and synchronous Gate 4 fast-path (`< 500 ms` budget) supporting `z3-solver` (arithmetic, quota bounds, guards) and `fizzbee` (bounded concurrent state spaces, with clean pure-Python fallback for self-contained Triad BFS checks), plus Windows (`pwsh`) and Linux preflight detection. Every formal spec must declare and verify the mandatory Triad: Safety Invariant, Non-Vacuity Reachability Canary (`NOT Completed` must produce a counterexample), and Weak-Fairness Liveness (no non-terminal deadlock traps). Enforce the Deterministic Domination Axiom in Gate 4 so any Triad violation immediately rejects acceptance regardless of classifier probabilities and triggers the 1-strike circuit breaker. See `## Implementation Decisions` section 4 in the parent PRD.

## Acceptance criteria

- [ ] Triad validator rejects any formal specification missing a Safety, Non-Vacuity Canary, or Liveness property before accepting green (`S2`, `S4`).
- [ ] Synchronous Gate 4 executes `z3-solver` / bounded `fizzbee` checks within `< 500 ms` and emits structured `provisional_pass` or shortest counterexample trace receipts (`S1`, `S6`, `S7`, `S9`).
- [ ] Deterministic Domination Axiom guarantees `VerdictAction.BLOCK`/promotion whenever a Triad solver fails, even if classifier outputs predict low defect probability.
- [ ] Prerequisite checker (`check_prereqs`) cleanly reports `z3-solver` and `fizzbee` availability on Windows `pwsh` and Linux without requiring JVM or Docker.
- [ ] Integration tests reproduce and catch `S1` (double-charge), `S2` (vacuous typo), `S4` (stuck `PENDING`), `S6` (double-click), `S7` (lease split-brain), and `S9` (`<=` off-by-one) end-to-end.

## Blocked by

- Blocked by `issues/003-invariants-lock-and-atomicity-gate2-firewall.md`

## User stories addressed

- User story 7
- User story 8
- User story 14
- User story 21
