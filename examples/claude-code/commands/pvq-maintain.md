---
description: Triage counterexamples offline with CounterexampleHealer, enforce 1-strike ECC healing, and protect .formal/invariants.lock.
argument-hint: "[spec-path-or-failure-reason]"
---

# `/pvq-maintain` — Counterexample Triage & 1-Strike ECC Maintenance

Target: `$ARGUMENTS`

Use this workflow when refactoring guarded code or diagnosing a failing PVQ verification run:

1. **Diagnose Counterexample Root Cause Offline:**
   ```bash
   quadgate pvq triage --workspace . --spec <path> --json
   ```
   Or invoke MCP `pvq_triage_trace` to classify into `SYNTAX_OR_TYPE_ERR`, `VACUOUS_DEADLOCK`, `STATE_EXPLOSION`, `MODEL_FIDELITY_BUG`, or `REAL_CODE_BUG`.
2. **Inspect Symbolic Statechart (Zero Chromium):**
   ```bash
   quadgate pvq statechart --spec <path> --diagram-type flowchart
   ```
3. **Apply 1-Strike ECC Healing Policy (Strict Lock Preservation):**
   - `SYNTAX_OR_TYPE_ERR` / `VACUOUS_DEADLOCK`: at most 1 bounded repair retry (`strike 0`), then escalate to Frontier on strike >= 1.
   - `REAL_CODE_BUG` / `MODEL_FIDELITY_BUG`: zero retries on cheap tiers; fix the implementation or model fidelity without relaxing `.formal/invariants.lock`.
4. **Authorized Contract Changes (`[bypass-gates]`):**
   - Only when the underlying business requirement genuinely changed, obtain explicit human `[bypass-gates]` approval, update the Triad spec, re-verify red-first mutation failure, and re-seal `.formal/invariants.lock` + `SPEC_AUDIT.md`.
