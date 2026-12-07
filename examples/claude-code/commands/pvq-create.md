---
description: Author a Triad formal spec, prove red-first concrete mutation failure, seal .formal/invariants.lock, and emit SPEC_AUDIT.md.
argument-hint: "[target-module-or-spec]"
---

# `/pvq-create` — Red-First PVQ Triad Specification

Target: `$ARGUMENTS`

Follow these steps strictly in order:

1. **Draft the Triad Specification (`specs/<name>.triad.json` or `.fizz`):**
   - Define `initial_state`, `actions` (decomposed into `>= k + 1` non-atomic transitions across `k` concrete `await`/`yield` boundaries unless guarded by an atomic DB `UNIQUE`/`FOR UPDATE` lock), and all three Triad properties:
     - `safety_invariants` (bad states never occur)
     - `canary_predicates` (non-vacuity reachability witness; prevents `S2` guard typos)
     - `liveness_predicates` (weak-fairness terminal completion; prevents `S4` deadlocks)
2. **Mandatory Red-First Concrete Code Mutation Verification:**
   - Temporarily inject a concrete bug into the target implementation (e.g., `<=` vs `<` off-by-one or missing lock) and run `quadgate pvq solve --spec <path> --json` (or MCP `pvq_solve`) to confirm the solver emits a counterexample (`all_passed=false`).
   - Restore the correct implementation and confirm `quadgate pvq solve --spec <path> --json` passes (`provisional_pass`).
3. **Seal Lockfile & Write 3-Line `SPEC_AUDIT.md`:**
   - Seal canonical SHA-256 invariant digests into `.formal/invariants.lock` and verify parity with `quadgate pvq check --json` (or MCP `pvq_check_invariants`).
   - Emit/update the 3-line human review card in `SPEC_AUDIT.md` (`Proven Law & Triad`, `Assumed Preconditions`, `Explicit Out-of-Scope & Receipt`) with zero placeholder values (`TBD`/`TODO`/`N/A`).
