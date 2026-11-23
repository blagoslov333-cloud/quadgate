## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Integrate code-level asynchronous property and interleaving verification directly into the synchronous Gate 4 fast-path using `fast-check` (`fc.scheduler()`) for TypeScript/JavaScript promises and `hypothesis` (`RuleBasedStateMachine`) for Python stateful workflows, complete with deterministic seed replay and minimal shrunk counterexamples. Unlike static value fuzzing, `fc.scheduler()` reorders real promise resolutions against mocked slow/failing network calls so TOCTOU and event-loop bugs are caught directly against application code with zero model drift. See `## Implementation Decisions` section 4 in the parent PRD.

## Acceptance criteria

- [ ] TypeScript/JS targets run a bounded `fast-check` `fc.scheduler()` harness within the synchronous `< 500 ms` Gate 4 budget (with explicit seed logging for instant deterministic replay).
- [ ] Python targets run a bounded `hypothesis` stateful runner checking registered invariants across randomized step sequences and outputting shrunk failure traces.
- [ ] Failing async interleavings emit structured `GateVerdict` counterexamples and respect the Deterministic Domination Axiom and 1-strike circuit breaker.
- [ ] Optional dependency probing handles missing `node`/`fast-check` or `hypothesis` gracefully via clear prerequisite diagnostics without breaking unrelated repos.
- [ ] End-to-end fixture tests verify catching a real async TypeScript promise-race bug (`S3`/`S6` style) and a Python stateful invariant violation directly against real code.

## Blocked by

- Blocked by `issues/004-triad-spec-validator-and-sync-z3-fizzbee-runner.md`

## User stories addressed

- User story 9
- User story 10
- User story 14
- User story 21
