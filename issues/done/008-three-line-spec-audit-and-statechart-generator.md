## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Build the deterministic symbolic statechart generator and 3-line human specification contract emitter (`SPEC_AUDIT.md`) on top of Triad solver outputs. Using $O(V + E)$ graph traversal (`< 0.1 ms`, zero headless Chromium/PNG rendering), render clean Mermaid `stateDiagram-v2` / `flowchart` artifacts marking valid paths, `.breaks` failing states, and shortest counterexample traces. Simultaneously generate or update the standardized 3-line `SPEC_AUDIT.md` review card per verified component (`1. Proven Law & Triad`, `2. Assumed Preconditions / Unchecked External SLAs`, `3. Explicit Out-of-Scope & Cryptographic Receipt`) so external vendor dependencies (`S10`) are surfaced prominently for 30-second human sign-off. See `## Implementation Decisions` section 6 in the parent PRD.

## Acceptance criteria

- [ ] Graph analyzer emits valid Mermaid statechart syntax from solver state graphs in `< 1 ms` without Chromium/Playwright overhead and highlights shortest counterexample transitions.
- [ ] `SPEC_AUDIT.md` emitter produces deterministic, bounded 3-line review cards containing exact AST hash, `.formal/invariants.lock` status, solver state count, and explicit external vendor assumptions (`S10`).
- [ ] Gate 4 / `pvq` verification rejects cards missing an explicit Assumed Preconditions or Out-of-Scope line so silent external assumptions cannot pass unnoticed.
- [ ] Tests validate Mermaid syntax validity (quoted labels, zero HTML tags), cycle/deadlock marking, and `SPEC_AUDIT.md` card updates on `S1`, `S2`, `S6`, and `S10` fixtures.

## Blocked by

- Blocked by `issues/004-triad-spec-validator-and-sync-z3-fizzbee-runner.md`

## User stories addressed

- User story 15
- User story 16
- User story 24
