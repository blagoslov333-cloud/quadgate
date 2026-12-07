---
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
