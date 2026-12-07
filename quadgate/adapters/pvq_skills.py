"""Shared DRY helpers for Cursor `.cursor/rules/pvq-formal.mdc` and Claude Code `.claude/commands/pvq-*.md`."""

from __future__ import annotations

from pathlib import Path

CURSOR_PVQ_RULE_FILENAME = "pvq-formal.mdc"

_CURSOR_PVQ_RULE_MDC = """---
description: PVQ-Stack formal verification rules for guarded specs, locks, auth, billing, ledger, and queue logic.
globs:
  - "specs/**"
  - ".formal/**"
  - "**/*auth*"
  - "**/*billing*"
  - "**/*ledger*"
  - "**/*lock*"
  - "**/*queue*"
alwaysApply: false
---

# QuadGate PVQ-Stack Formal Verification Rule

Apply this workflow whenever editing formal specifications (`.triad.json`, `.fizz`, `specs/**`), `.formal/invariants.lock`, or stateful concurrency, lock, auth, billing, ledger, and queue code:

1. **Mandatory Red-First Mutation Proof:**
   - Express every specification as a **Triad** (`safety_invariants`, `canary_predicates` for non-vacuity, and `liveness_predicates` for weak-fairness completion).
   - Before sealing `.formal/invariants.lock`, temporarily mutate the concrete target implementation (`<` vs `<=`, missing mutex/atomic DB guard, dropped state transition) and verify `quadgate pvq solve` (or MCP `pvq_solve`) catches the counterexample red-first, then restore and prove green.
2. **AST Yield-Boundary Atomicity (`k + 1` Rule):**
   - Any function with `k` yield/await boundaries must model `>= k + 1` non-atomic transitions across yields unless backed by a verified `UNIQUE` constraint, `ON CONFLICT`, or `SELECT ... FOR UPDATE` lock.
3. **Immutable `.formal/invariants.lock` & 3-Line `SPEC_AUDIT.md`:**
   - Never weaken or edit `.formal/invariants.lock` directly without explicit human `[bypass-gates]` approval.
   - Maintain an up-to-date 3-line contract card in `SPEC_AUDIT.md` (`1. Proven Law & Triad`, `2. Assumed Preconditions`, `3. Explicit Out-of-Scope & Receipt`) with zero placeholder text.
4. **Deterministic Domination & 1-Strike ECC:**
   - Run `quadgate pvq check --json` and `quadgate pvq solve --json` (or `quadgate ci-gate`) before completing work.
   - On counterexamples, visualize with `quadgate pvq statechart --spec <path>` and diagnose via `quadgate pvq triage --spec <path>`.
"""

_CLAUDE_PVQ_CREATE_MD = """---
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
"""

_CLAUDE_PVQ_VERIFY_MD = """---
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
"""

_CLAUDE_PVQ_MAINTAIN_MD = """---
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
"""

_CLAUDE_PVQ_STATECHART_MD = """---
description: Generate and validate deterministic O(V + E) Mermaid statecharts highlighting .breaks states and shortest counterexample traces.
argument-hint: "[spec-path]"
---

# `/pvq-statechart` — Symbolic Mermaid Statechart Visualizer

Target: `$ARGUMENTS`

Render a deterministic symbolic statechart with zero Chromium/Playwright overhead:

1. **Generate Flowchart or `stateDiagram-v2`:**
   ```bash
   quadgate pvq statechart --spec <path> --diagram-type flowchart
   quadgate pvq statechart --spec <path> --diagram-type stateDiagram-v2 --json
   ```
   Or invoke MCP `pvq_triage_trace` with `triad_result` / `state_graph`.
2. **Inspect Failure Annotations:**
   - Failing states are tagged `[.breaks]` (`classDef breaks`).
   - Deadlocks (non-terminal out-degree 0 sinks) are tagged `DEADLOCK`.
   - Non-terminal cycle traps are tagged `CYCLE_TRAP`.
   - Shortest counterexample paths from `s0` are computed via $O(V + E)$ BFS and highlighted with `[COUNTEREXAMPLE]`.
3. **Verify Structural Syntax:**
   - Confirm `syntax_errors` is empty (`validate_mermaid_syntax`) with zero raw HTML tags and balanced brackets/quotes.
"""

CLAUDE_PVQ_COMMANDS: dict[str, str] = {
    "pvq-create.md": _CLAUDE_PVQ_CREATE_MD,
    "pvq-verify.md": _CLAUDE_PVQ_VERIFY_MD,
    "pvq-maintain.md": _CLAUDE_PVQ_MAINTAIN_MD,
    "pvq-statechart.md": _CLAUDE_PVQ_STATECHART_MD,
}


def get_cursor_pvq_rule_template() -> str:
    """Return canonical `.cursor/rules/pvq-formal.mdc` content."""
    return _CURSOR_PVQ_RULE_MDC


def get_claude_pvq_command_templates() -> dict[str, str]:
    """Return canonical `.claude/commands/pvq-*.md` templates keyed by filename."""
    return dict(CLAUDE_PVQ_COMMANDS)


def _write_if_changed(dest: Path, content: str) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        try:
            if dest.read_text(encoding="utf-8") == content:
                return dest
        except OSError:
            pass
    dest.write_text(content, encoding="utf-8")
    return dest


def install_cursor_pvq_skills(workspace_root: str | Path) -> list[Path]:
    """Install `.cursor/rules/pvq-formal.mdc` idempotently inside `workspace_root`."""
    ws_root = Path(workspace_root)
    rule_path = ws_root / ".cursor" / "rules" / CURSOR_PVQ_RULE_FILENAME
    return [_write_if_changed(rule_path, _CURSOR_PVQ_RULE_MDC)]


def install_claude_pvq_skills(workspace_root: str | Path) -> list[Path]:
    """Install `.claude/commands/pvq-*.md` idempotently inside `workspace_root`."""
    ws_root = Path(workspace_root)
    commands_dir = ws_root / ".claude" / "commands"
    written: list[Path] = []
    for filename, content in CLAUDE_PVQ_COMMANDS.items():
        written.append(_write_if_changed(commands_dir / filename, content))
    return written


__all__ = [
    "CLAUDE_PVQ_COMMANDS",
    "CURSOR_PVQ_RULE_FILENAME",
    "get_claude_pvq_command_templates",
    "get_cursor_pvq_rule_template",
    "install_claude_pvq_skills",
    "install_cursor_pvq_skills",
]
