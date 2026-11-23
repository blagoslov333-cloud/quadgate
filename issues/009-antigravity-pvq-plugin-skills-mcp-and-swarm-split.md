## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Package the complete PVQ-Stack Antigravity 2.0 user experience into the QuadGate plugin bundle and stdio MCP bridge. Ship four native Antigravity skills (`/pvq-create` with mandatory red-first mutation verification, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart`), three MCP tools (`pvq_solve`, `pvq_check_invariants`, `pvq_triage_trace`) alongside `quadgate-kernel`, and ready-to-run Swarm playbooks enforcing a blind **Extractor vs. Breaker** split (`pvq-spec-extractor` caged to `specs/**` vs. `pvq-adversarial-breaker` caged to `tests/.repro/**`) so no authoring agent grades its own invariants. See `## Implementation Decisions` section 6 in the parent PRD.

## Acceptance criteria

- [ ] `write_plugin_bundle` and `install_global_plugin` install `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, and `/pvq-statechart` skills cleanly into the Antigravity plugin directory.
- [ ] `/pvq-create` enforces the mandatory red-first mutation step (mutates concrete code, confirms red counterexample, restores green) before sealing `.formal/invariants.lock` and writing `SPEC_AUDIT.md`.
- [ ] `mcp_bridge` exposes `pvq_solve`, `pvq_check_invariants`, and `pvq_triage_trace` over stdio backed by the daemon with graceful in-memory fallback.
- [ ] Swarm playbook templates enforce disjoint `WRITE` cages (`specs/**` vs. `tests/.repro/**`) and blind spec extraction without passing author reasoning to the breaker.
- [ ] End-to-end Antigravity plugin bundle tests and MCP tool JSON-RPC tests pass cleanly.

## Blocked by

- Blocked by `issues/006-async-tier2-daemon-queue-tlc-quint-kani.md`
- Blocked by `issues/007-decision1-triage-drift-and-ecc-counterexample-loop.md`
- Blocked by `issues/008-three-line-spec-audit-and-statechart-generator.md`

## User stories addressed

- User story 17
- User story 18
- User story 19
- User story 25
