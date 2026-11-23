## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Build the detached Asynchronous Tier-2 Verification Queue inside QuadGate's persistent localhost daemon (`127.0.0.1:8787`) and SQLite state store for heavy formal solvers (`TLC` + runtime JSON trace validation, `Quint`/`Apalache`, `Kani`, and `Lean 4`, running `2 s – 60 s`). When Gate 4 fast-path finishes under `< 500 ms` with `provisional_pass`, the daemon enqueues deep state-space exploration without freezing the IDE, persists cryptographic verification receipts keyed by normalized function AST hash and commit SHA, and emits an out-of-band counterexample failure / branch un-mergeable alert whenever deep verification catches a defect. Include CLI commands (`daemon verify-status`) to inspect queued, sealed, and failed proofs. See `## Implementation Decisions` section 4 in the parent PRD.

## Acceptance criteria

- [ ] Synchronous Gate 4 returns within `< 500 ms` (`provisional_pass`) while dispatching heavy `TLC`/`Quint`/`Kani` jobs asynchronously to the persistent daemon queue.
- [ ] SQLite verification store records `sealed` vs `failed` receipts indexed by `(workspace_hash, fn_name, fn_ast_hash, commit_sha)`.
- [ ] `TLC` trace-validation adapter supports replaying runtime JSON trace files against `.tla` specs and flags implementation-to-model divergence cleanly.
- [ ] Deep counterexample discoveries revert or flag dirty branches and produce actionable diagnostic receipts surfaced via CLI and MCP status queries.
- [ ] Daemon lifecycle and worker-queue integration tests pass cleanly without blocking IDE hooks or leaking orphan subprocesses on shutdown.

## Blocked by

- Blocked by `issues/004-triad-spec-validator-and-sync-z3-fizzbee-runner.md`

## User stories addressed

- User story 11
- User story 22
- User story 23
