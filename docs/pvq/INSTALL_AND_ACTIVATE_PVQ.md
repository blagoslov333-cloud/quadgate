# How to Reinstall & Activate the QuadGate PVQ-Stack Plugin

## What you are reinstalling (and why)

You do **not** need to `pip install` anything again. The `quadgate` Python package is already **editable-installed** into Python 3.12 directly from:

- `C:\Users\blagoslov333\F\quadgate` (branch `feat/pvq-stack`, commit `7a1cb11`)

What needs updating is the **Antigravity global plugin bundle** in:

- `C:\Users\blagoslov333\.gemini\config\plugins\quadgate`

That directory still holds the older pre-PVQ bundle (only `skills\quadgate\SKILL.md` and the older hook). Reinstalling refreshes it with:

- 4 new skills: `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart`
- Blind Swarm playbook: `playbooks\pvq_swarm_extractor_breaker.md`
- Updated Gate 2 firewall hook (`hooks\antigravity_hook.py`) supporting Antigravity 2.0 `write_file(Path=..., Content=...)` checks

---

## Step 1 — Reinstall the Antigravity global plugin bundle

Run in PowerShell:

```powershell
cd C:\Users\blagoslov333\F\quadgate
python -m quadgate.adapters.antigravity_plugin --install-global
```

Verify the new skill folders now exist in `C:\Users\blagoslov333\.gemini\config\plugins\quadgate\skills\`:

```powershell
Get-ChildItem "$env:USERPROFILE\.gemini\config\plugins\quadgate\skills" -Directory | ForEach-Object { $_.Name }
```

Expected folders: `pvq-create`, `pvq-maintain`, `pvq-statechart`, `pvq-verify`, `quadgate`.

---

## Step 2 — Start the QuadGate daemon & verify PVQ endpoints

The daemon is currently stopped (`QuadGate daemon: stopped`). Start it and confirm the PVQ endpoints respond cleanly:

```powershell
quadgate daemon stop
quadgate daemon start
quadgate daemon status
quadgate daemon verify-status
quadgate doctor
```

Expected result:
- `quadgate daemon status` shows the daemon running on `127.0.0.1:8787`.
- `quadgate daemon verify-status` reports `daemon running at 127.0.0.1:8787` (instead of `daemon stopped`).

---

## Step 3 — Reload Antigravity

Restart **Antigravity** (or disable/re-enable the `quadgate` plugin in **Plugins Manager**) so the `quadgate-kernel` MCP server reconnects and registers:

- **MCP tools:** `pvq_solve`, `pvq_check_invariants`, `pvq_triage_trace` (plus the existing `quadgate_*` tools)
- **Slash skills:** `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart`

---

## Optional — Native Sync Tier-1 & Async Tier-2 solvers

Sync Tier-1 already works out of the box using Node (`fast_check`) and built-in Python fallbacks (`python_smt_fallback` and `python_bfs` for `z3`, `hypothesis`, and `fizzbee`).

- To use native Python packages instead of fallbacks:
  ```powershell
  pip install z3-solver hypothesis
  ```
- Optional Async Tier-2 external toolchains (only needed if running live Tier-2 checks for those languages):
  - `tla2tools.jar` (TLA+ / TLC; Java 8 is already present)
  - `quint`
  - `rustc` / `kani`
  - `lean`

---

## Remaining before merging / release

1. **Complete Issue `010` (`HITL`):** Run and sign off on `issues/010-pvq-e2e-benchmark-suite-and-calibration-audit.md` (`S1`–`S10` benchmarks, Gate 4 `< 500 ms` latency check, `ECE <= 0.04` conformal calibration audit, and manual review of generated `SPEC_AUDIT.md` cards and Mermaid statecharts).
2. **Merge `feat/pvq-stack` into `main`:** Because `quadgate` is editable-installed from `C:\Users\blagoslov333\F\quadgate`, do not switch that repo back to `main` until `feat/pvq-stack` is merged (or reinstall the global bundle if you switch branches).
