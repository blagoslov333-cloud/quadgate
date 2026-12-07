---
description: Run full PVQ-Stack verification across .formal/invariants.lock, AST yield atomicity, Sync Tier-1 solvers, and SPEC_AUDIT.md.
argument-hint: "[workspace-or-spec-path]"
---

# `/pvq-verify` — Full PVQ Verification & Deterministic Domination Audit

Target: `$ARGUMENTS`

Execute the full verification pipeline before concluding changes on guarded code:

1. **Verify Invariant Locks, Yield Atomicity & Contract Card:**
   ```bash
   quadgate pvq check --workspace . --json
   ```
   Confirm `lock_ok=true`, `atomicity_ok=true`, and `spec_audit_ok=true` (or invoke MCP `pvq_check_invariants`).
2. **Execute Sync Tier-1 Triad & Boundary Proofs (`< 500 ms`):**
   ```bash
   quadgate pvq solve --workspace . --solver auto --json
   ```
   Or target a single spec via `--spec <path>` (or MCP `pvq_solve`).
3. **Check Daemon Receipt Status & CI Gate:**
   ```bash
   quadgate daemon verify-status --json
   quadgate ci-gate --workspace . --format markdown
   ```
4. **Enforce Deterministic Domination (`P(Accept | Oracle Fails) = 0`):**
   - Never approve or finalize changes if any lockfile, yield-boundary, `SPEC_AUDIT.md`, or Triad proof fails.
