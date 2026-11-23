## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Implement the deterministic Stage-2A anti-reward-hacking firewall inside Gate 2 (`PreToolUse`) and the micro-shim, covering cryptographic SHA-256 invariant lockfiles (`.formal/invariants.lock`) and mechanical AST yield-boundary atomicity checks (`k` concrete yields require `>= k + 1` model transitions). Any mutation that weakens or edits locked invariant formulas without explicit human `[bypass-gates]` confirmation—or any formal spec that collapses multi-await code into fewer atomic actions—is deterministically blocked in `< 1 ms` with an actionable `ViolationReceipt` surfaced cleanly in the hook and MCP responses. See `## Implementation Decisions` section 3 in the parent PRD.

## Acceptance criteria

- [ ] Canonical SHA-256 hashing and verification of `.formal/invariants.lock` rejects unauthorized invariant weakening (`balance >= -1000 or True`, `\/ TRUE`) deterministically in `< 1 ms` (`S5`).
- [ ] Mechanical atomicity check compares Tree-sitter `yield_boundary_count` (`k`) against declared model action transitions and hard-blocks collapsed models (`1 < k + 1`) unless backed by a verified DB `UNIQUE` or transaction lock (`S3`).
- [ ] Explicit human `[bypass-gates]` or contract-update workflows cleanly allow intentional invariant updates and refresh lock digests.
- [ ] `ViolationReceipt` exposes exact rule ID (`INV_FORMAL_LOCK_TAMPER` / `INV_ATOMICITY_COLLAPSED`), violated path, and remediation steps across Antigravity hooks and `quadgate_verify_mutation`.
- [ ] Adversarial red-team and firewall integration tests pass verifying zero bypasses under daemon-up and daemon-down conditions.

## Blocked by

- Blocked by `issues/002-function-ast-hash-and-yield-boundary-indexer.md`

## User stories addressed

- User story 5
- User story 6
- User story 14
