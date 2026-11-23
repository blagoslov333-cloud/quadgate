## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Deliver normalized per-function BLAKE2b AST hashing and single-counted concurrency/I/O yield-boundary extraction across Python, TypeScript/JavaScript, Rust, and Go inside the Pass-0 AST indexer, SQLite FTS cache, and CLI index diagnostics. Function AST hashing must strip comments, formatting whitespace, and block-level docstrings so cosmetic edits and sibling function additions inside a file yield identical function hashes (`< 3 ms` delta checks), while logic/operator edits (`<=` vs `<`) alter the hash immediately. Yield extraction must count each `await`, lock, transaction, or external I/O boundary once (never double-counting a nested `call` inside an `await`) and persist `function_hashes` and `yield_boundary_count` in the index store. See `## Implementation Decisions` section 2 in the parent PRD.

## Acceptance criteria

- [ ] `IndexedGist` exposes `function_hashes` and `yield_boundary_count` (with yield sites) across Python, TS/JS, Rust, and Go extractors.
- [ ] Formatting changes, comment edits, docstring updates, and unrelated sibling helper additions keep the verified function's BLAKE2b AST hash strictly unchanged (`S8` cosmetic invariance).
- [ ] Operator, guard, and concurrency mutations immediately alter the target function's AST hash (`S2`, `S3`, `S9`).
- [ ] Single `await db.write_state(...)` expressions count as `1` yield boundary (not `2` or `3`), while un-awaited sync I/O/lock calls count `1` each.
- [ ] Indexer delta sync and SQLite storage tests verify `< 5 ms` incremental parsing at `$0.00` token cost.

## Blocked by

None - can start immediately

## User stories addressed

- User story 4
- User story 5
